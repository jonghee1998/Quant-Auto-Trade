"""한국 6차(설계 #188) 테스트: 합성 값만(인터넷·DB 접속 없음). 종목은 TEST01 같은 가짜 코드."""
import numpy as np
import pandas as pd
import pytest

from quant.kr import experiments6 as E6
from quant.kr import panel as P

T = pd.Timestamp


def _row(code, concept, start, end, filed, value, variant=None, fp="2013Q1"):
    return {"code": code, "concept": concept, "period_start": start, "period_end": end, "filed_date": filed, "value": value, "variant": variant,
            "fiscal_period": fp}


def test_merge_prefers_api_drops_net_income_and_old_annual_values():
    api = pd.DataFrame([_row("TEST01", "revenue", "2015-01-01", "2015-03-31", "2015-05-15", 100.0),
                        _row("TEST01", "net_income", "2015-01-01", "2015-03-31", "2015-05-15", 9.0)]).drop(columns="variant")
    xbrl = pd.DataFrame([_row("TEST01", "revenue", "2015-01-01", "2015-03-31", "2015-05-15", 101.0, "CFS"),      # API와 겹침 → 버림
                         _row("TEST01", "revenue", "2014-10-01", "2014-12-31", "2015-03-30", 90.0, "CFS"),       # 빈칸 채움
                         _row("TEST01", "net_income", "2014-10-01", "2014-12-31", "2015-03-30", 8.0, "CFS"),     # 순이익은 비운다
                         _row("TEST01", "revenue", "2010-01-01", "2010-12-31", "2011-03-30", 300.0, "OFS")])     # 2011 사업연도 전 1년 값
    out, n = E6.merge_fund(api, xbrl)
    assert sorted(out["value"]) == [90.0, 100.0] and set(out["source"]) == {"api", "xbrl"}
    assert n["XBRL 중 API와 겹쳐 버림"] == 1 and n["XBRL 2011 사업연도 전 1년 값 버림"] == 1 and "net_income" not in set(out["concept"])
    assert E6.span_class(None, "2015-03-31") == "at" and E6.span_class("2015-01-01", "2015-09-30") == "9m"


def test_variant_clash_blanks_growth_only_when_both_variants_known_and_differ():
    f = pd.DataFrame([_row("TEST01", "op_income", "2013-04-01", "2013-06-30", "2013-08-14", 5.0, "CFS"),
                      _row("TEST01", "op_income", "2012-04-01", "2012-06-30", "2012-08-14", 4.0, "OFS"),
                      _row("TEST02", "op_income", "2013-04-01", "2013-06-30", "2013-08-14", 5.0, "CFS"),
                      _row("TEST02", "op_income", "2012-04-01", "2012-06-30", "2012-08-14", 4.0, "CFS"),
                      _row("TEST03", "op_income", "2016-04-01", "2016-06-30", "2016-08-14", 5.0, None),       # API 줄(변형 모름)
                      _row("TEST03", "op_income", "2015-04-01", "2015-06-30", "2015-08-14", 4.0, "OFS")])
    for c in ("filed_date", "period_start", "period_end"):
        f[c] = pd.to_datetime(f[c])
    assert E6.variant_clash(f, T("2013-09-30")) == {"TEST01"}
    assert E6.variant_clash(f, T("2016-09-30")) == {"TEST01"}            # 모르는 쪽이 있으면 비우지 않는다
    assert E6.variant_clash(f, T("2013-08-14")) == set()                 # 접수 당일은 아직 모른다


def test_patched_build_excludes_financials_everywhere_and_restores():
    corp = pd.DataFrame({"code": ["TEST10", "TEST20"], "induty_code": ["64110", "26410"]})
    uni0, ff0 = P.universe, P.fund_features
    P_calls = {}
    with E6.patched(corp, pd.DataFrame(), {}, {}):
        P_calls["u"] = P.universe
        assert P.universe is not uni0 and P.fund_features is not ff0
        fin = E6.is_fin(corp, pd.Index(["TEST10", "TEST20", "TEST30"]))
        assert list(fin) == [True, False, False]                            # 업종을 모르면 넣는다
    assert P.universe is uni0 and P.fund_features is ff0                   # 밖에서는 원래대로(다른 실험·장부에 새지 않는다)


def test_section_b_starts_at_first_month_over_80_percent_and_needs_60_months():
    months = list(pd.date_range("2012-01-31", periods=90, freq="ME"))
    avail = {t: pd.Series([True] * (7 if i < 10 else 9) + [False] * (3 if i < 10 else 1)) for i, t in enumerate(months)}
    s = E6.section_b(avail, months)
    assert s["start"] == "2012-11-30" and s["months"] == 80 and s["pass"]
    short = E6.section_b(avail, months[:69])
    assert short["months"] == 59 and not short["pass"]


def test_g3_full_uses_every_candidate_month_and_the_early_part_too():
    months = list(pd.date_range("2014-01-31", periods=48, freq="ME"))
    idx = pd.Index(["TEST01", "TEST02", "TEST03", "TEST04"])
    avail = {t: pd.Series([True, True, True, t.year >= 2016], index=idx) for t in months}
    alive = pd.Series([True, True, True, False], index=idx)
    g = E6.g3_full(avail, alive, months)
    assert g["차이"] == pytest.approx(0.5) and g["앞쪽(2012~2015) 차이"] == pytest.approx(1.0) and not g["pass"]
    ok = E6.g3_full({t: pd.Series(True, index=idx) for t in months}, alive, months)
    assert ok["차이"] == 0.0 and ok["pass"]


def test_g1_seam_compares_api_and_xbrl_on_the_same_key_including_q4():
    rows = [_row("TEST01", "revenue", "2015-01-01", "2015-12-31", "2016-03-30", 400.0), _row("TEST01", "revenue", "2015-01-01", "2015-09-30", "2015-11-14", 290.0, fp="2015Q3누적"),
            _row("TEST01", "equity", None, "2015-12-31", "2016-03-30", 50.0)]
    api = pd.DataFrame(rows).drop(columns="variant")
    xbrl = pd.DataFrame([dict(r, variant="CFS") for r in rows])
    g = E6.g1_seam(api, xbrl)
    assert g["겹친 값"] == 4 and g["같은 비율"] == 1.0 and g["pass"]       # 1년·9개월·자본·4분기(1년 − 9개월)
    bad = xbrl.assign(value=xbrl["value"] * 1.1)
    assert not E6.g1_seam(api, bad)["pass"]


def test_conditions_and_conclusions_follow_the_registered_table():
    m = {"mdd": -0.30, "base_mdd": -0.28, "down": {"mean": -0.04, "base": -0.05}, "excess_no_crisis": 0.003, "vs_cap": 0.0025}
    stress = {"슬리피지 0.30%": 0.002, "사라짐 −100%": 0.001, "체결 한 달 늦춤": 0.001}
    c = E6.conditions(m, stress, 0.004, 0.002, (0.003, 0.002))
    assert c["pass"]
    c2 = E6.conditions(m, stress, 0.004, -0.001, (0.003, -0.001))
    assert c2["fails"] == ["출처 두 쪽(XBRL 시절·API 시절)", "한쪽 쏠림 아님"]
    assert E6.conclusion({"code": "재현"}, c).startswith("재현 + 추가 조건 전부")
    assert "자동매매 후보에서 닫는다" in E6.conclusion({"code": "재현"}, c2)
    assert E6.conclusion({"code": "반증"}, None).startswith("반증") and E6.conclusion({"code": "판정 불가"}, None).startswith("판정 불가")
    assert E6.N_TRIALS == 342 and E6.PLAN_ISSUE == 188 and E6.TH_MAIN == 0.0040


def test_gate_failure_stops_before_lock_and_numbers(monkeypatch):
    """관문 하나라도 미달이면 잠그지 않고 멈춘다 — 수익을 계산하지 않는다."""
    from quant.kr import oneshot
    calls = []
    monkeypatch.setattr(E6, "g0_c1", lambda *a, **k: {"pass": False})
    monkeypatch.setattr(E6, "g1_seam", lambda *a, **k: {"pass": True})
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: [])
    monkeypatch.setattr(oneshot, "acquire", lambda *a, **k: calls.append("lock"))
    monkeypatch.setattr(E6.L, "build", lambda *a, **k: (_ for _ in ()).throw(AssertionError("build는 G0 미달이면 안 불려도 된다")) if False else E6.L.Dataset())
    monkeypatch.setattr(E6.L, "market", lambda p, dates, g: type("M", (), {"me": []})())
    monkeypatch.setattr(E6.P.Panel, "build", classmethod(lambda cls, px, traded_by="rows": type("Pn", (), {"traded": pd.DataFrame({"TEST01": [True]})})()))
    monkeypatch.setattr(E6.E2, "all_scores", lambda *a, **k: (_ for _ in ()).throw(AssertionError("점수를 계산하면 안 된다")))
    px = pd.DataFrame({"date": pd.to_datetime(["2020-03-02", "2020-03-03"]), "code": ["TEST01", "TEST01"]})
    res = E6.run_round(px, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(columns=["code", "induty_code"]), None, period="oos", sha="abc", log=lambda s: None)
    assert res["json"]["main"]["code"] == "판정 불가" and calls == [] and "판정 불가" in res["md"]
    with pytest.raises(SystemExit, match="밖 표본"):
        E6.run_round(px, pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), None, period="dev", sha="abc", log=lambda s: None)


def test_second_run_is_refused_when_locked(monkeypatch):
    from quant.kr import oneshot
    monkeypatch.setattr(oneshot, "taken", lambda conn, key: ["K6_LOCK"])
    monkeypatch.delenv("K6_RERUN", raising=False)
    with pytest.raises(SystemExit, match="한 번만"):
        E6.run_round(pd.DataFrame({"date": []}), pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), object(), period="oos", sha="abc", log=lambda s: None)
    assert np.isfinite(E6.SD_DEV)


def test_report_mode_is_wired_and_does_not_touch_the_lock():
    """판정 #216 도구 손질: 보고 전용 모드는 잠금·실험 장부를 건드리지 않는다(코드에 oneshot 호출이 없다)."""
    import inspect

    from quant.kr import run
    assert "k6-report" in inspect.getsource(run.main)
    src = inspect.getsource(E6.report)
    assert "oneshot" not in src and "basket" not in src and "DbRegistry" not in src


def test_net_income_account_names_are_matched_and_ledger_ignores_them():
    """API 계정 이름 '당기순이익(손실)' 같은 꼴도 순이익으로 맞춘다. 주문 없는 장부는 v1(순이익 없이 검증)을 지켜 순이익 줄을 버린다."""
    import inspect

    from quant.ingest.dart import concept_of
    from quant.kr import ledger
    assert [concept_of(x) for x in ("당기순이익", "당기순이익(손실)", "분기순이익(손실)", "반기 순이익", "법인세차감전 순이익", "영업이익(손실)")] == \
        ["net_income", "net_income", "net_income", "net_income", None, "op_income"]
    assert 'fund["concept"] != "net_income"' in inspect.getsource(ledger.record_due)
