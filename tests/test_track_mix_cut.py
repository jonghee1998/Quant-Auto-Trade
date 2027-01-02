"""통합 바구니(#701) 누수 관문: 날짜 잘라 비교·합성 자료(정지·상장폐지·재개·편입)·d 환율 흔들기·이름 바뀐 코드 수. 합성 시세·가짜 종목만 — 인터넷·DB 없음."""
import dataclasses as dc

import numpy as np
import pandas as pd
from mixhelp import IDX, YEARS, FakeStore, make_bundle

from quant.lab.track import cutcheck as CC
from quant.lab.track import feats as FE
from quant.lab.track import gates as G
from quant.lab.track import kr as KR
from quant.lab.track import mixdata as MD
from quant.lab.track import mixscore as MS
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_mix as TM

KNOBS = {"mom_m": 11, "trend_m": 10}
SEAM_OK = {"ok": True, "corr": 0.99, "months": 30, "min_corr": 0.95}
INFO = TM.MIX["TK_RULE_6"]


def bundle6():
    return make_bundle(n_ke=2, n_ks=3, ke_from="2002-01-02", ks_from="2002-01-02")


class Clock:
    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def test_clean_bundle_passes_cut_and_leaked_future_score_is_caught(monkeypatch, tmp_path):
    """정상 자료는 잘라 비교·합성 자료가 모두 통과. 결정 날 뒤 값을 읽는 가짜 점수는 다르게 나와 cut.ok False → 확인 실행 금지."""
    ok = CC.mix_cut(bundle6(), INFO, KNOBS)
    assert ok["ok"] is True and ok["cuts"] >= 3 and ok["days"] > 0 and ok["diff"] == 0 and ok["order_runs"] > 0 and ok["order_diff"] == 0
    assert ok["synthetic"]["ok"] is True and ok["ver"] == CC.VERSION
    orig = MS.Scorer._row
    monkeypatch.setattr(MS.Scorer, "_row", lambda self, name, i: orig(self, name, min(i + 1, len(self.p.days) - 1)))       # 하루 뒤 값을 흘린 점수
    bad = CC.mix_cut(bundle6(), INFO, KNOBS)
    assert bad["ok"] is False and bad["diff"] > 0
    monkeypatch.setattr(G, "_one_mix", lambda conn, store, sp, clock: G.mix_gate(bundle6(), INFO, KNOBS, seam=SEAM_OK, years=YEARS, clock=Clock(0.001)))
    monkeypatch.setattr(SP, "REGISTRY", {"TK_RULE_6": SP.REGISTRY["TK_RULE_6"]})
    store, logs = FakeStore(), []
    assert G.run(None, store, "t", tmp_path, logs.append) == 0
    t = store.puts["lab/track/gates.json"]["tests"]["TK_RULE_6"]
    assert t["cut"]["ok"] is False and t["pass"] is False and "연결 함수 없음" not in str(t["cut"])
    assert TR._cut_ok(store, SP.REGISTRY["TK_RULE_6"], logs.append, "t") is False           # 확인 실행 금지(잠그지 않음)


def test_synthetic_halt_delist_resume_join_each_fail_when_behavior_differs(monkeypatch):
    """정지(그날 못 사고팔아 재개 날 체결)·상장폐지(그 전엔 후보·마지막 값 그대로)·재개·편입(나타나기 전엔 후보 아님)이 기대와 같으면 통과, 다르면 그 경우만 실패."""
    s = CC.mix_synthetic()
    assert s == {CC.SYN_HALT: True, CC.SYN_DELIST: True, CC.SYN_JOIN: True, "ok": True}
    monkeypatch.setattr(MD, "_stock_flags", lambda p, cols: (pd.DataFrame(True, index=p.dates, columns=cols), pd.DataFrame(True, index=p.dates, columns=cols)))   # 정지 날에도 사고팔 수 있다고 함
    h = CC.mix_synthetic()
    assert h[CC.SYN_HALT] is False and h[CC.SYN_DELIST] is True and h["ok"] is False
    monkeypatch.undo()
    orig = FE.stock_candidates
    monkeypatch.setattr(FE, "stock_candidates", lambda st, d, n=200: orig(st, pd.Timestamp(d) + pd.Timedelta(days=14), n))   # 2주 뒤 자료로 후보를 고름
    j = CC.mix_synthetic()
    assert j[CC.SYN_JOIN] is False and j["ok"] is False


def test_score_fx_of_d_does_not_move_d_score_but_d_minus_1_does():
    """점수의 원화 환산은 d−1 환율: d 환율을 바꿔도 d 점수는 같고 d−1 환율을 바꾸면 달라진다. d 환율을 쓰는 표는 잡힌다."""
    b = bundle6()
    idx = b.fx.index
    d = [x for x in MD.decision_days(idx) if x < idx[-1]][10]
    assert G.mix_fx_check(b, INFO.main, KNOBS, [d]) == {"ok": True, "dates": 1, "leaks": 0, "sensitive": True}
    fx2 = b.fx.copy()
    fx2[d] *= 1.37
    a, c = b.make_tab(None, fx2).loc[d], b.tab.loc[d]
    assert np.allclose(a.to_numpy(float), c.to_numpy(float), equal_nan=True)
    same_day = lambda t=None, f=None: FE.krw_table(b.book[["SPX", *b.us_cols]], b.fx if f is None else f, b.book[[x for x in b.book.columns if x not in ["SPX", *b.us_cols]]])[list(b.book.columns)]   # noqa: E731
    leak = G.mix_fx_check(dc.replace(b, make_tab=same_day), INFO.main, KNOBS, [d])
    assert leak["leaks"] == 1 and leak["ok"] is False
    assert G.mix_fx_check(dc.replace(b, make_tab=None), INFO.main, KNOBS, [d])["ok"] is False          # 모르면 실패


def test_name_changed_code_count_in_gate_json_and_zero_warns_without_blocking():
    """한국 ETF·주식 원자료에서 이름이 2개 이상인 코드 수가 숫자로 적힌다. 0이면 '이름 시점 확인 안 됨' 경고만(막지 않음)."""
    idx = pd.bdate_range("2020-01-01", periods=5)
    etf = {"name": pd.DataFrame({"E1": ["가짜A"] * 2 + ["가짜B"] * 3, "E2": ["가짜C"] * 5}, index=idx)}
    stock = {"name": pd.DataFrame({"S1": ["가짜D", "가짜E", "가짜E", "가짜F", "가짜F"], "S2": ["가짜G"] * 5, "S3": ["가짜H", "가짜I"] + [None] * 3}, index=idx)}
    n = G.mix_name_changes({"etf": etf, "stock": stock})
    assert n == {"etf": 1, "stock": 2, "total": 3}
    z = G.mix_name_changes({"etf": {"name": etf["name"][["E2"]]}, "stock": {}})
    assert z["total"] == 0 and z["warn"] == "이름 시점 확인 안 됨"
    t = G.mix_gate(bundle6(), INFO, KNOBS, seam=SEAM_OK, years=YEARS, clock=Clock(0.001))
    assert t["name_changes"]["total"] == 0 and t["pass"] is True          # 경고만, 막지 않음


# ---------------------------------------------------------------- 처음부터 다시 만들기(가짜 한국 ETF·주식 원자료로 실제 build_bundle)

def _world(monkeypatch):
    """실제 build_bundle(읽기는 가짜): 미국 수익·환율·코스피200·한국 ETF 긴 표·한국 주식 긴 표를 합성으로 만들어 통합 바구니 묶음을 만든다. 종목 이름·코드는 모두 가짜."""
    rng = np.random.default_rng(7)
    names = [*FE.RULE4_ETF, *FE.RULE4_ETF.values(), "SPY", "SPX"]
    rets = pd.DataFrame({c: rng.normal(0.0003, 0.01, len(IDX)) for c in names}, index=IDX)
    fx = pd.Series(1300.0 + np.arange(len(IDX)) * 0.05, index=IDX)
    k = pd.DataFrame({"K": rng.normal(0.0004, 0.01, len(IDX))}, index=IDX)
    spec = dc.replace(SP.REGISTRY["TK_RULE_6"], kr_load=lambda c, s: (k, pd.DataFrame({"K": 0.0}, index=IDX), []))
    monkeypatch.setattr(TR, "_load", lambda c, s, sp: (rets, fx, pd.DataFrame(0.0, index=IDX, columns=rets.columns), {"sha": {}}, [], {}))

    def join(sp, c, s, r, d):
        kr, kd, _ = sp.kr_load(c, s)
        return r.join(TR.align_kr_returns(kr, r.index)), d.join(TR.align_kr_dividends(kd, r.index)), []
    monkeypatch.setattr(TR, "_join_korea", join)
    rows, px = [], []
    for i, code in enumerate(("101", "102", "103")):
        c = 100.0 * np.cumprod(1 + rng.normal(0.0004, 0.01, len(IDX)))
        for d, v in zip(IDX, c):
            rows.append((d, code, f"가짜ETF{code}", v, v * 0.999, f"가짜지수{code}", 1000.0 + v, 1e9))
    etf = pd.DataFrame(rows, columns=["date", "code", "name", "close", "nav", "index_name", "index_close", "value"])
    for i, code in enumerate(("900010", "900020", "900030", "900040")):
        c = 1000.0 * np.cumprod(1 + rng.normal(0.0004, 0.015, len(IDX)))
        r = np.r_[0.0, c[1:] / c[:-1] - 1]
        for d, v, rr in zip(IDX, c, r):
            px.append((d, code, f"가짜종목{i}", "KOSPI", rr, v, 1e9, (i + 1) * 1e11 + v, 1e6, v, v))
    px = pd.DataFrame(px, columns=["date", "code", "name", "market", "ret", "close", "value", "mcap", "volume", "high", "low"])
    monkeypatch.setattr(KR, "kr_etf_read", lambda store: (etf, []))
    monkeypatch.setattr(KR, "kr_stock_read", lambda conn, store: (px, []))
    b, us, kr = MD.build_bundle(None, None, spec, need_etf=True, need_stock=True)
    assert b is not None and not us and not kr and b.cut_build is not None and b.tradable is not None
    return b


def test_rebuilt_from_cut_inputs_passes_and_a_leak_inside_the_reading_code_is_caught(monkeypatch):
    """한국 ETF 수익·분배금과 주식 자격을 d까지의 원자료로 처음부터 다시 만들어 비교한다. 읽는 코드가 다음 날 값을 섞으면(전체 표를 잘라 비교하면 양쪽에 같은 값이 남는 경우) 잡힌다."""
    b = _world(monkeypatch)
    days = [d for d in MD.decision_days(b.book.index) if d.year == 2004][-2:]
    ok = CC.mix_cut(b, INFO, KNOBS, dates=days, synthetic=False)
    assert ok["ok"] is True and ok["cuts"] == 3 and ok["diff"] == 0 and ok["order_diff"] == 0 and ok["order_runs"] == 3
    assert b.cut_build(days[0]).book.index[-1] == days[0] and b.cut_build(days[0]).raw["etf"]["dates"][-1] <= days[0]
    orig = KR.kr_etf_make

    def leaky(df):
        e, bad = orig(df)
        return ({**e, "ret": e["ret"].shift(-1), "div": e["div"].shift(-1)} if e else e), bad      # 다음 날 수익·분배금을 그날에 섞음
    monkeypatch.setattr(KR, "kr_etf_make", leaky)
    bad = CC.mix_cut(_world(monkeypatch), INFO, KNOBS, dates=days, synthetic=False)
    assert bad["ok"] is False and (bad["diff"] > 0 or bad["order_diff"] > 0 or "why" in bad)


def test_pre2010_kospi200_seam_uses_yesterdays_rate_for_scores_and_reading_rate_of_d_moves_nothing():
    """2010 전 코스피200(EWY × 환율) 점수 표: 결정 날 d의 환율을 1.37배 해도 d의 값은 같고 d−1 환율을 바꾸면 달라진다(장부용 lag=0은 d 환율이 남아 달라진다)."""
    days = pd.bdate_range("2003-01-02", periods=400)
    rng = np.random.default_rng(3)
    close = 20.0 * np.cumprod(1 + rng.normal(0.0003, 0.012, len(days)))
    rows = [(d, float(c), 1.0) for d, c in zip(days, close)]
    fx = pd.Series(1200.0 + rng.normal(0, 5, len(days)), index=days)

    class Inp:
        conn = store = None
        frames = staticmethod(lambda: (pd.DataFrame({"date": []}), pd.DataFrame({"date": []})))
        ewy = staticmethod(lambda: (rows, [(d, float(v)) for d, v in fx.items()]))
    d = days[300]

    def k(lag, at, mult=1.37):
        f = fx.copy()
        f[at] = f[at] * mult
        return KR.kr_make(Inp, fx_lag=lag, t=d, fx=f, seam=False)[0]["K"]
    base = k(1, d, 1.0)
    assert base.index[-1] == d and np.isfinite(base.to_numpy()).all()
    assert k(1, d).equals(base) and not np.allclose(k(1, days[299]).to_numpy(), base.to_numpy())
    assert not np.isclose(k(0, d).iloc[-1], base.iloc[-1]) and np.isclose(k(0, d, 1.0).iloc[-1], KR.kr_make(Inp, 0, d, seam=False)[0]["K"].iloc[-1], atol=1e-3)
