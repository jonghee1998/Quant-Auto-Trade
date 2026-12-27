"""통합 바구니(#701) 한국 자료 관문(TK_GATES 넓히기): 흔들기·당긴 판·이음 상관·후보 수·빈 날·시간 관문·로그에 종목 코드 없음.
합성 시세·가짜 종목·가짜 연결만 — 인터넷·DB 없음."""
import json

import numpy as np
import pandas as pd
import pytest

from mixhelp import YEARS, FakeStore, make_bundle
from quant.lab.track import gates as G
from quant.lab.track import mixscore as MS
from quant.lab.track import run as TR
from quant.lab.track import spec as SP
from quant.lab.track import tests_mix as TM

KNOBS = {"mom_m": 11, "trend_m": 10}
SEAM_OK = {"ok": True, "corr": 0.99, "months": 30, "min_corr": 0.95}


class Clock:
    def __init__(self, step):
        self.t, self.step = 0.0, step

    def __call__(self):
        self.t += self.step
        return self.t


def bundle6():
    return make_bundle(n_ke=2, n_ks=3, ke_from="2002-01-02", ks_from="2002-01-02")


def gate(b=None, sid="TK_RULE_6", **kw):
    kw.setdefault("seam", SEAM_OK)
    kw.setdefault("years", YEARS)
    kw.setdefault("clock", Clock(0.001))
    return G.mix_gate(b or bundle6(), TM.MIX[sid], {**KNOBS}, **kw)


def test_clean_scores_pass_shake_and_gate():
    t = gate()
    assert t["shake"]["leaks"] == 0 and t["shake"]["sensitive"] is True and t["shake"]["dates"] >= 1
    assert t["pass"] is True and t["reasons"] == []


def test_leaky_score_fails_and_blocks_run(monkeypatch, tmp_path):
    """① 결정일 뒤 값을 바꾸자 점수가 바뀌면(미래를 본 점수) 실패 → 실행 금지."""
    orig = MS.Scorer._row

    def leaky(self, name, i):
        return orig(self, name, min(i + 1, len(self.p.days) - 1))     # 하루 뒤 값을 읽는 점수
    monkeypatch.setattr(MS.Scorer, "_row", leaky)
    t = gate()
    assert t["shake"]["leaks"] > 0 and t["shake"]["ok"] is False and t["pass"] is False
    assert any("흔들기" in r for r in t["reasons"])
    spec = SP.REGISTRY["TK_RULE_6"]
    monkeypatch.setattr(SP, "REGISTRY", {"TK_RULE_6": spec})
    monkeypatch.setattr(G, "_one_mix", lambda conn, store, sp, clock: gate())
    store = FakeStore()
    assert G.run(None, store, "t", tmp_path, lambda s: None) == 0
    assert store.puts["lab/track/gates.json"]["tests"]["TK_RULE_6"]["pass"] is False
    assert TR._gate_ok(store.puts and _store_with(store), spec, lambda s: None, "t") is False


def _store_with(store):
    class S:
        def get_json(self, key, default=None):
            return store.puts.get(key, default)
    return S()


def test_pulled_day_same_fails(monkeypatch):
    """② 한국 열을 하루 당겨도 한국 후보의 점수·목록이 같으면(한국 자료를 못 보는 검사) 실패 — 미국 열만 당겨져서는 통과하지 못한다."""
    monkeypatch.setattr(G, "pull_korea_day", lambda data, kr: data)
    t = gate()
    assert t["shake"]["sensitive"] is False and t["shake"]["ok"] is False and t["pass"] is False
    monkeypatch.undo()
    assert gate()["shake"]["sensitive"] is True


def test_pull_korea_day_moves_only_korean_columns():
    """한국 열(코스피200·한국 ETF·주식)만 하루 당기고 미국 열은 그대로 둔다."""
    b = bundle6()
    kr = {c for c, k in b.kinds.items() if k in ("kr_etf", "kr_stock")}
    out = G.pull_korea_day({"tab": b.tab}, kr)["tab"]
    for c in b.tab.columns:
        want = b.tab[c].shift(-1) if c in kr else b.tab[c]
        pd.testing.assert_series_equal(out[c], want)
    assert {"K", "KE_0", "KS_0"} <= kr and "SPX" not in kr


def _blocked(monkeypatch, tmp_path, t):
    """관문 결과 t를 gates.json에 적고 gated 실행이 막히는지(TR._gate_ok) 돌려준다."""
    spec = SP.REGISTRY["TK_RULE_6"]
    monkeypatch.setattr(SP, "REGISTRY", {"TK_RULE_6": spec})
    monkeypatch.setattr(G, "_one_mix", lambda conn, store, sp, clock: t)
    store = FakeStore()
    G.run(None, store, "t", tmp_path, lambda s: None)
    return not TR._gate_ok(_store_with(store), spec, lambda s: None, "t")


def _leaky_elig(b, grp, k=None, order_only=False):
    """자격 함수가 다음 거래일 수익을 보는 묶음: grp('stock'|'etf')의 후보를 다음 날 수익 상위 k개(order_only면 전부, 순서만 다음 날 수익순)로 정한다."""
    import dataclasses as dc
    orig = b.elig_from

    def leaky(fr, cols):
        def fn(d):
            if d not in fr.index or fr.index.get_loc(d) + 1 >= len(fr):
                return []
            nxt = fr.iloc[fr.index.get_loc(d) + 1][cols].sort_values(ascending=False)
            return list(nxt.index if order_only else nxt.index[:k])
        return fn

    def ef(raw):
        e, s = orig(raw)
        cols = [c for c in raw[grp]["ret"].columns]
        f = leaky(raw[grp]["ret"], cols)
        return (f, s) if grp == "etf" else (e, f)
    e0, s0 = ef(b.raw)
    return dc.replace(b, elig_from=ef, elig_etf=e0 if grp == "etf" else b.elig_etf, elig_stock=s0 if grp == "stock" else b.elig_stock)


@pytest.mark.parametrize("grp,sid", [("stock", "TK_RULE_6"), ("etf", "TK_RULE_6"), ("etf", "TK_RULE_5")])
def test_future_looking_eligibility_fails(monkeypatch, tmp_path, grp, sid):
    """① 결정일 뒤 시총(주식)·거래대금(ETF) 같은 원자료를 보는 자격 함수는 후보 목록이 달라져 실패 → 실행 금지."""
    b = _leaky_elig(bundle6(), grp, 2 if grp == "etf" else 3)
    t = gate(b, sid)
    assert t["shake"]["leaks"] > 0 and t["pass"] is False
    assert _blocked(monkeypatch, tmp_path, t) is True


def test_order_only_eligibility_leak_fails():
    """후보 집합은 같고 순서만 다음 날 값에 따라 바뀌는 누수도 후보 목록 비교로 잡힌다."""
    t = gate(_leaky_elig(bundle6(), "stock", order_only=True))
    assert t["shake"]["leaks"] > 0 and t["pass"] is False


def test_leak_only_late_is_caught(monkeypatch):
    """뒤 날짜에서만 새는 점수는 첫 날만 보는 검사로는 못 잡는다 — 처음·가운데·끝과 한국 후보가 있는 날을 함께 본다."""
    orig = MS.Scorer._row

    def late(self, name, i):
        return orig(self, name, len(self.p.days) - 1 if self.p.days[i] >= pd.Timestamp("2005-01-01") else i)
    monkeypatch.setattr(MS.Scorer, "_row", late)
    t = gate()
    assert t["shake"]["leaks"] > 0 and t["pass"] is False


def test_book_value_leak_in_rule9_caught(monkeypatch):
    """RULE_9의 6개월 늦춘 BE/ME(x)를 결정일 뒤 값으로 읽는 점수도 잡는다(흔드는 표에 x가 들어 있어야 함)."""
    x = pd.DataFrame(np.random.default_rng(5).normal(size=(28, 3)), index=pd.date_range("1983-07-01", periods=28, freq="YS-JUL"), columns=["UA", "UB", "UC"])
    b = make_bundle(n_ke=0, n_ks=0, x=x)
    info = TM.MIX["TK_RULE_9"]
    base = G.mix_shake(b, info.main, {**KNOBS, "w_val": 1 / 3})
    assert base["leaks"] == 0 and base["dates"] > 0
    orig = MS.Scorer._row
    monkeypatch.setattr(MS.Scorer, "_row", lambda self, name, i: orig(self, name, len(self.p.days) - 1 if name == "v" else i))
    assert G.mix_shake(b, info.main, {**KNOBS, "w_val": 1 / 3})["leaks"] > 0


def test_rows_after_seal_fail(monkeypatch):
    """2025-07 뒤 줄이 있는 묶음은 실패."""
    from quant.lab.track import rules as R
    monkeypatch.setattr(R, "LAST", pd.Timestamp("2005-12-31"))
    t = gate()
    assert t["rows_after_seal"] > 0 and t["pass"] is False and any("2025-07 뒤" in r for r in t["reasons"])


def test_stock_candidates_over_cap_fail(monkeypatch):
    """한국 주식 후보가 상한(200)을 넘으면 실패."""
    from quant.lab.track import kr as KR
    monkeypatch.setattr(KR, "STOCK_TOP_N", 2)
    t = gate()
    assert t["cands"]["stock_max"] == 3 and t["cands"]["ok"] is False and t["pass"] is False


def test_raw_calendar_hole_and_korean_blank_fail():
    """③ 한국 ETF·주식의 원본 달력이 석 달 통째로 빠졌거나 한국 열에 빈 날이 있으면 자료 대기(건수·비율은 json에)."""
    b = bundle6()
    hole = b.raw["etf"]["dates"]
    b.raw["etf"]["dates"] = hole[(hole < "2003-07-01") | (hole > "2003-09-30")]
    t = gate(b)
    assert t["blank"]["raw"]["etf"]["cal_gaps"] >= 1 and t["blank"]["raw_cal_gaps"] >= 1 and t["pass"] is False and any(TR.WAIT in r for r in t["reasons"])
    b2 = bundle6()
    b2.book.iloc[600:660, b2.book.columns.get_loc("KE_0")] = np.nan
    b2.book.iloc[600:660, b2.book.columns.get_loc("KS_1")] = np.nan
    t2 = gate(b2)
    assert t2["blank"]["kr_blank_cells"] == 120 and t2["blank"]["ratio"] > 0 and t2["pass"] is False
    assert gate()["blank"]["raw_cal_gaps"] == 0


def test_no_rebuild_function_fails_closed():
    """원자료·자격 재계산 함수가 없는 묶음은 후보 목록을 흔들 수 없으므로 실패."""
    import dataclasses as dc
    t = gate(dc.replace(bundle6(), elig_from=None))
    assert t["shake"]["ok"] is False and t["pass"] is False


class SeqClock:
    """재는 구간마다 정한 초만큼 걸린 것처럼 하는 시계(시작·끝 두 번 부름)."""
    def __init__(self, durs):
        self.durs, self.n, self.t = list(durs), 0, 0.0

    def __call__(self):
        if self.n % 2 == 1:
            self.t += self.durs[self.n // 2]
        self.n += 1
        return self.t


def test_time_gate_uses_costliest_window():
    """④ 뒤 구간(한국 후보가 늘어난 때)만 비싸도 한도를 넘으면 막는다 — 첫 구간만 재지 않는다."""
    info = TM.MIX["TK_RULE_6"]
    cheap = G.mix_time_check(bundle6(), info, KNOBS, YEARS, SeqClock([0.001] * 4))
    assert cheap["ok"] is True
    late = G.mix_time_check(bundle6(), info, KNOBS, YEARS, SeqClock([0.001, 30.0, 0.001, 30.0]))
    assert late["ok"] is False and late["blocked"] == ["Q"]
    early = G.mix_time_check(bundle6(), info, KNOBS, YEARS, SeqClock([30.0, 0.001, 30.0, 0.001]))
    assert early["blocked"] == ["Q"] and early["cells"]["Q"] == late["cells"]["Q"]


def _seams():
    idx = pd.bdate_range("2009-01-01", "2012-12-31")
    rng = np.random.default_rng(3)
    k = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
    near = k * (1 + rng.normal(0, 0.0005, len(idx)))
    far = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
    return k, near, far


def test_one_mix_real_path_seam_cases(monkeypatch):
    """⑥ 실제 경로(_one_mix → _seam_real): 상관 0.95 미만·읽기 이유 있음·예외는 자료 대기, 상관이 충분하고 묶음이 정상이면 통과."""
    from quant.lab.track import kr as KR
    from quant.lab.track import mixdata as MD
    k, near, far = _seams()
    monkeypatch.setattr(MD, "build_bundle", lambda *a, **kw: (bundle6(), [], []))
    spec = SP.REGISTRY["TK_RULE_6"]
    monkeypatch.setattr(KR, "_k_levels", lambda store: (k, None, None))

    def run(ewy):
        monkeypatch.setattr(KR, "_ewy", ewy)
        return G._one_mix(None, None, spec, Clock(0.001), years=YEARS)

    def boom(conn):
        raise RuntimeError("가짜")
    low, why, err, good = run(lambda c: (far, None, None)), run(lambda c: (near, None, "읽기 실패")), run(boom), run(lambda c: (near, None, None))
    for t in (low, why, err):
        assert t["pass"] is False and t["seam"]["ok"] is False and any(TR.WAIT in r and "이음" in r for r in t["reasons"])
    assert low["seam"]["corr"] < 0.95
    assert good["seam"]["ok"] is True and good["pass"] is True and good["reasons"] == []
    monkeypatch.setattr(KR, "_k_levels", lambda store: (k, None, "K 없음"))
    assert run(lambda c: (near, None, None))["pass"] is False


def test_seam_corr_below_095_waits():
    """③ 이음 상관 < 0.95면 자료 대기."""
    idx = pd.bdate_range("2009-01-01", "2012-12-31")
    rng = np.random.default_rng(3)
    k = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
    near = k * (1 + rng.normal(0, 0.0005, len(idx)))
    far = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))), index=idx)
    good, bad = G.seam_check(near, k), G.seam_check(far, k)
    assert good["ok"] is True and good["corr"] >= 0.95
    assert bad["ok"] is False and bad["corr"] < 0.95
    t = gate(seam=bad)
    assert t["pass"] is False and any(r.startswith(TR.WAIT) and "이음" in r for r in t["reasons"])
    assert gate(seam=None)["pass"] is False                                  # 모름은 실패
    assert G.seam_check(near.iloc[:30], k.iloc[:30])["ok"] is False          # 겹치는 달 모자람


def test_counts_and_blank_ratio_in_json():
    """④ 후보 수·빈 날 비율이 건수로 json에 들어간다. 빈 날이 있으면 자료 대기."""
    t = gate()
    c, bl = t["cands"], t["blank"]
    assert c["etf_days"] > 0 and c["stock_days"] > 0 and c["stock_max"] == 3 and c["stock_cap"] == 200 and c["days"] > 0
    assert bl["blank_cells"] == 0 and bl["ratio"] == 0.0 and bl["cells"] > 0
    json.dumps(t)
    b = bundle6()
    b.book.iloc[600:610, b.book.columns.get_loc("K")] = np.nan          # 2003~2006 구간 안 코스피200 빈 날
    t2 = gate(b)
    assert t2["blank"]["gaps_kr"] > 0 and t2["pass"] is False and any(TR.WAIT in r for r in t2["reasons"])
    b9 = make_bundle(n_ke=0, n_ks=0)
    assert gate(b9, "TK_RULE_5")["cands"]["ok"] is False                    # 한국 ETF 후보가 하루도 없음
    assert gate(make_bundle(n_ke=2, n_ks=0, ke_from="2002-01-02"), "TK_RULE_6")["cands"]["ok"] is False        # 주식 후보 없음


def test_time_gate_over_150_min():
    """⑤ 시간 어림이 150분을 넘으면 실행 불가."""
    ok = G.mix_time_check(bundle6(), TM.MIX["TK_RULE_6"], KNOBS, YEARS, Clock(0.1))
    assert ok["ok"] is True and ok["cells"]["Q"] > 0
    over = gate(clock=Clock(30.0))
    assert over["time"]["ok"] is False and over["time"]["blocked"] and over["pass"] is False
    assert any("실행 불가" in r for r in over["reasons"])
    m = G.mix_time_check(bundle6(), TM.MIX["TK_RULE_6"], KNOBS, YEARS, Clock(30.0), limit=1e9)["cells"]["Q"]
    assert G.mix_time_check(bundle6(), TM.MIX["TK_RULE_6"], KNOBS, YEARS, Clock(30.0), limit=m)["ok"] is True          # 정확히 한도는 통과
    assert G.mix_time_check(bundle6(), TM.MIX["TK_RULE_6"], KNOBS, YEARS, Clock(30.0), limit=m - 0.01)["ok"] is False


def test_run_writes_gates_without_codes(monkeypatch, tmp_path):
    """⑥ gates.json·로그·md에 종목 코드·이름 없음, 통과가 적히면 gated 테스트가 돈다. 기존 테스트는 그대로 등록."""
    b = bundle6()
    ids = list(TM.MIX_IDS)
    reg = {i: SP.REGISTRY[i] for i in ids}
    monkeypatch.setattr(SP, "REGISTRY", reg)
    monkeypatch.setattr(G, "_one_mix", lambda conn, store, sp, clock: G.mix_gate(b, TM.MIX[sp.id], {k: v[0] for k, v in sp.knobs.items()} if sp.id != "TK_RULE_9" else {**KNOBS},
                                                                                  seam=SEAM_OK, years=YEARS, clock=Clock(0.001)))
    logs, store = [], FakeStore()
    assert G.run(None, store, "t", tmp_path, logs.append) == 0
    tests = store.puts["lab/track/gates.json"]["tests"]
    assert set(tests) == set(ids)
    for i in ids:
        assert tests[i]["cands"]["days"] > 0 and "ratio" in tests[i]["blank"]
    assert tests["TK_RULE_6"]["pass"] is True
    assert TR._gate_ok(_store_with(store), SP.REGISTRY["TK_RULE_6"], logs.append, "t") is True
    blob = json.dumps(store.puts, default=str) + "\n".join(logs) + "".join(p.read_text(encoding="utf-8") for p in tmp_path.iterdir() if p.is_file())
    assert "KE_" not in blob and "KS_" not in blob


def test_real_path_fail_closed_when_bundle_missing(monkeypatch):
    """자료를 못 읽으면(bundle None) 통과가 아니라 자료 대기."""
    from quant.lab.track import mixdata as MD
    monkeypatch.setattr(MD, "build_bundle", lambda *a, **k: (None, ["x"], []))
    t = G._one_mix(None, None, SP.REGISTRY["TK_RULE_6"], time_clock := Clock(1.0))
    assert t["pass"] is False and TR.WAIT in t["reasons"][0] and "KS_" not in t["reasons"][0]
