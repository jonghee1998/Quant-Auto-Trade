"""14차 자료 받기(quant/ingest/oecd.py): 가짜 FRED 응답만, 인터넷 없음."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from quant.ingest import oecd as O
from quant.ingest.http import Response


class St:
    def __init__(self):
        self.b, self.j, self.f = {}, {}, {}

    def put(self, k, v):
        self.b[k] = v

    def put_json(self, k, v):
        self.j[k] = json.loads(json.dumps(v))

    def get_json(self, k, d=None):
        return self.j.get(k, d)

    def put_frame(self, k, v):
        self.f[k] = v.copy()

    def get_frame(self, k):
        return self.f.get(k)


def fake(missing=("AUSCPALTT01IXNBM", "CPALTT01AUM661S", "CPALTT01AUM661N", "FRACPALTT01IXNBM")):
    def fetch(url, params=None, headers=None):
        s = params["series_id"]
        assert params["api_key"] == "가짜키" and params["observation_start"] == O.START
        if s in missing:
            return Response(400, json.dumps({"error_message": "Bad Request. The series does not exist."}))
        obs = [{"date": "1975-01-01", "value": "7.5"}, {"date": "1975-02-01", "value": "."}, {"date": "1975-03-01", "value": "7.1"}]
        return Response(200, json.dumps({"observations": obs}))
    return fetch


def test_run_saves_series_and_skips_missing():
    st = St()
    logs = []
    res = O.run(fake(), st, "가짜키", log=logs.append, sleep=lambda s: None, today="2026-12-03")
    assert "CPI_AU" in res["없음"] and "IR3TIB01AUM156N" in res["받음"] and "DEXJPUS" in res["받음"] and "CPI_FR" in res["받음"]
    m = st.j["macro/manifest.json"]
    assert m["IR3TIB01JPM156N"]["kind"] == "oecd" and m["DEXJPUS"]["kind"] == "fx" and m["DEXJPUS"]["rows"] == 2   # '.'(빈 값)은 버림
    df = O.load(st, "IR3TIB01JPM156N")
    assert list(df["value"]) == [7.5, 7.1] and df["date"].iloc[0] == pd.Timestamp("1975-01-01")
    assert "macro/raw/2026-12-03/DEXJPUS.csv" in st.b
    assert m["CPI_FR"]["series_id"] == "CPALTT01FRM661S" and m["CPI_JP"]["series_id"] == "JPNCPALTT01IXNBM"   # 후보를 차례로
    assert set(O.load(st, "CPI_FR")["series"]) == {"CPI_FR"}
    assert not any("가짜키" in x for x in logs)                         # 키는 로그에 남기지 않는다
    assert O.load(st, "없는시리즈") is None


def test_probe_saves_nothing():
    st = St()
    res = O.run(fake(missing=()), st, "가짜키", log=lambda *_: None, sleep=lambda s: None, probe=True, only=["DEXJPUS"])
    assert res["받음"] == ["DEXJPUS"] and st.j == {} and st.f == {}


def test_exports_use_first_existing_candidate_and_record_name():
    st = St()
    # 한국 수출은 달러 원계열이 없고 자국 통화 원계열만 있는 경우 → 두 번째 후보, 일본은 계절 조정만 있는 경우 → 마지막 후보
    miss = {"XTEXVA01KRM667N", "XTEXVA01JPM667N", "XTEXVA01JPM664N"}
    allm = set(O.RATES) | set(sum(O.CPI_CANDIDATES.values(), [])) | set(O.FX)
    O.run(fake(missing=tuple(miss)), st, "가짜키", log=lambda m: None, sleep=lambda s: None, today="2026-12-07", only=["EXP_KR", "EXP_JP", "EXP_US"])
    m = st.j["macro/manifest.json"]
    assert m["EXP_KR"]["series_id"] == "XTEXVA01KRM664N" and m["EXP_JP"]["series_id"] == "XTEXVA01JPM667S"
    assert m["EXP_US"]["series_id"] == "XTEXVA01USM667N" and m["EXP_US"]["kind"] == "oecd"
    assert "macro/oecd/EXP_KR.parquet" in st.f and "macro/raw/2026-12-07/EXP_JP.csv" in st.b
    assert len(O.EXPS) == 17 and allm  # 17개국


# ---------------------------------------------------------------- 덮어쓰기 보호·시리즈 고정(가짜 합성 값만)

def spec_fetch(spec: dict, calls: list):
    """spec: 시리즈 → 줄 수(None = HTTP 오류, 없는 시리즈는 60줄)."""
    def fetch(url, params=None, headers=None):
        sid = params["series_id"]
        calls.append(sid)
        n = spec.get(sid, 60)
        if n is None:
            return Response(400, json.dumps({"error_message": "Bad Request. The series does not exist."}))
        obs = [{"date": f"{1975 + i // 12}-{i % 12 + 1:02d}-01", "value": "7.5"} for i in range(n)]
        return Response(200, json.dumps({"observations": obs}))
    return fetch


def go(spec, st, only, today="2026-12-03", calls=None):
    return O.run(spec_fetch(spec, [] if calls is None else calls), st, "가짜키", log=lambda *_: None, sleep=lambda s: None, today=today, only=only)


def snap(st: St):
    return (dict(st.b), {k: v.to_csv(index=False) for k, v in st.f.items()}, json.loads(json.dumps(st.j)))


RATE = "IR3TIB01AUM156N"
FIRST, SECOND = "FRACPALTT01IXNBM", "CPALTT01FRM661S"


def test_oecd_keeps_stored_when_shrunk():
    st = St()
    go({}, st, [RATE])
    before = snap(st)
    res = go({RATE: 20}, st, [RATE], today="2026-12-10")
    assert res["받음"] == [] and res["없음"] == [RATE] and res["덮지 않음"] == [RATE]
    assert snap(st) == before and "macro/raw/2026-12-10/" + RATE + ".csv" not in st.b


def test_oecd_one_shrunk_others_saved():
    st = St()
    other = "IR3TIB01CAM156N"
    go({}, st, [RATE, other])
    res = go({RATE: 20, other: 61}, st, [RATE, other], today="2026-12-10")
    assert res["받음"] == [other] and res["덮지 않음"] == [RATE] and len(st.f[f"macro/oecd/{RATE}.parquet"]) == 60
    assert st.j["macro/manifest.json"][other]["rows"] == 61 and st.j["macro/manifest.json"][RATE]["vintage"] == "2026-12-03"


def test_oecd_same_response_twice_saves_again():
    st = St()
    go({}, st, [RATE])
    res = go({}, st, [RATE], today="2026-12-10")
    assert res["받음"] == [RATE] and res["없음"] == [] and "덮지 않음" not in res and "macro/raw/2026-12-10/" + RATE + ".csv" in st.b


def test_oecd_pinned_series_ignores_revived_first_candidate():
    st = St()
    go({FIRST: None}, st, ["CPI_FR"])                                               # 앞 후보가 없어 둘째 후보로 저장
    assert st.j["macro/manifest.json"]["CPI_FR"]["series_id"] == SECOND
    calls = []
    res = go({FIRST: 80, SECOND: 62}, st, ["CPI_FR"], today="2026-12-10", calls=calls)   # 앞 후보가 새로 살아남
    assert calls == [SECOND] and res["받음"] == ["CPI_FR"] and "덮지 않음" not in res
    m = st.j["macro/manifest.json"]["CPI_FR"]
    assert m["series_id"] == SECOND and m["rows"] == 62 and m["vintage"] == "2026-12-10"


def test_oecd_stored_series_empty_or_error_keeps_stored():
    for bad in (None, 0):                                                            # HTTP 오류 / 빈 값
        st = St()
        go({FIRST: None}, st, ["CPI_FR"])
        before = snap(st)
        res = go({SECOND: bad, FIRST: 80}, st, ["CPI_FR"], today="2026-12-10")        # 다음 후보(앞 후보)가 정상이어도
        assert res["받음"] == [] and res["없음"] == ["CPI_FR"] and res["덮지 않음"] == ["CPI_FR"]
        assert snap(st) == before


def test_oecd_stored_without_manifest_entry():
    for mutate in (lambda m: m.pop("CPI_FR"), lambda m: m.update({"CPI_FR": "x"}), lambda m: m.update({"CPI_FR": {"rows": 1}}),
                   lambda m: m.update({"CPI_FR": {"series_id": 5}})):
        st = St()
        go({FIRST: None}, st, ["CPI_FR", RATE])
        mutate(st.j["macro/manifest.json"])
        st.j["macro/manifest.json"].pop(RATE)                                          # 금리(후보 하나뿐)도 항목 없음
        before = snap(st)
        calls = []
        res = go({RATE: 20}, st, ["CPI_FR", RATE], today="2026-12-10", calls=calls)
        assert calls == [RATE] and res["덮지 않음"] == [RATE, "CPI_FR"] and res["받음"] == [] and res["없음"] == [RATE, "CPI_FR"]   # CPI는 HTTP 0회, 금리는 자기 이름으로 물었으나 짧아져 덮지 않음
        assert snap(st) == before
        res = go({RATE: 61}, st, [RATE], today="2026-12-17")                           # 금리는 정상이면 갱신(manifest도 다시 적힘)
        assert res["받음"] == [RATE] and st.j["macro/manifest.json"][RATE]["series_id"] == RATE and st.j["macro/manifest.json"][RATE]["rows"] == 61


def test_oecd_no_stored_uses_next_candidate():
    st = St()
    st.put_frame("macro/oecd/CPI_FR.parquet", pd.DataFrame({"date": [], "series": [], "value": []}))   # 0줄 저장본은 없는 것과 같다
    calls = []
    res = go({FIRST: None}, st, ["CPI_FR"], calls=calls)
    assert calls == [FIRST, SECOND] and res["받음"] == ["CPI_FR"] and st.j["macro/manifest.json"]["CPI_FR"]["series_id"] == SECOND


def test_oecd_accepts_after_stored_removed():
    st = St()
    go({}, st, [RATE])
    del st.f[f"macro/oecd/{RATE}.parquet"]
    res = go({RATE: 20}, st, [RATE], today="2026-12-10")
    assert res["받음"] == [RATE] and "덮지 않음" not in res and len(st.f[f"macro/oecd/{RATE}.parquet"]) == 20


def test_probe_ignores_stored_and_follows_candidate_order():
    st = St()
    go({FIRST: None}, st, ["CPI_FR"])                                                # 저장본(둘째 후보, 60줄)이 든 저장소
    before = snap(st)
    calls = []
    res = O.run(spec_fetch({FIRST: 5}, calls), st, "가짜키", log=lambda *_: None, sleep=lambda s: None, probe=True, only=["CPI_FR"])
    assert calls == [FIRST] and res["받음"] == ["CPI_FR"] and "덮지 않음" not in res and snap(st) == before   # 5줄이어도 검사 없이 앞 후보부터


FX_NAME = "DEXKOUS"


def test_oecd_fx_without_manifest_entry_asks_own_name():
    st = St()
    go({}, st, [FX_NAME])
    assert f"macro/fx/{FX_NAME}.parquet" in st.f
    st.j["macro/manifest.json"].pop(FX_NAME)
    before = snap(st)
    calls = []
    res = go({FX_NAME: 20}, st, [FX_NAME], today="2026-12-10", calls=calls)              # 짧은 응답 → 덮지 않음
    assert calls == [FX_NAME] and res["받음"] == [] and res["없음"] == [FX_NAME] and res["덮지 않음"] == [FX_NAME] and snap(st) == before
    res = go({FX_NAME: 61}, st, [FX_NAME], today="2026-12-17")                           # 정상 응답 → 갱신, series_id가 자기 이름으로 다시 적힘
    m = st.j["macro/manifest.json"][FX_NAME]
    assert res["받음"] == [FX_NAME] and "덮지 않음" not in res and m["series_id"] == FX_NAME and m["kind"] == "fx" and m["rows"] == 61
    assert len(st.f[f"macro/fx/{FX_NAME}.parquet"]) == 61


EXP = "EXP_FR"
EXP_FIRST, EXP_SECOND = "XTEXVA01FRM667N", "XTEXVA01FRM664N"


def test_oecd_export_pinned_to_stored_series():
    st = St()
    go({EXP_FIRST: None}, st, [EXP])                                                     # 달러 원계열이 없어 둘째 후보(자국 통화)로 저장
    assert st.j["macro/manifest.json"][EXP]["series_id"] == EXP_SECOND
    before = snap(st)
    calls = []
    res = go({EXP_FIRST: 80, EXP_SECOND: 62}, st, [EXP], today="2026-12-10", calls=calls)     # (1) 앞 후보가 살아나도 저장된 시리즈만
    assert calls == [EXP_SECOND] and res["받음"] == [EXP] and "덮지 않음" not in res
    m = st.j["macro/manifest.json"][EXP]
    assert m["series_id"] == EXP_SECOND and m["rows"] == 62
    before = snap(st)
    res = go({EXP_FIRST: 80, EXP_SECOND: None}, st, [EXP], today="2026-12-17")           # (2) 저장된 시리즈가 오류 → 덮지 않음(앞 후보가 정상이어도)
    assert res["받음"] == [] and res["없음"] == [EXP] and res["덮지 않음"] == [EXP] and snap(st) == before
    st.j["macro/manifest.json"].pop(EXP)                                                 # (3) manifest 항목 없음 → HTTP 0회로 덮지 않음
    before = snap(st)
    calls = []
    res = go({EXP_FIRST: 80, EXP_SECOND: 80}, st, [EXP], today="2026-12-24", calls=calls)
    assert calls == [] and res["받음"] == [] and res["없음"] == [EXP] and res["덮지 않음"] == [EXP] and snap(st) == before


class BadRead(St):
    def get_frame(self, k):
        raise OSError("읽기 실패")


def test_oecd_get_frame_error_writes_nothing():
    st = BadRead()
    with pytest.raises(OSError):
        go({}, st, [RATE])
    assert st.b == {} and st.f == {} and st.j == {}


def test_main_exit_code_oecd(monkeypatch):
    import sys

    import quant.dl.store as S
    import quant.ingest.http as H
    monkeypatch.setenv("FRED_API_KEY", "가짜키")
    monkeypatch.setattr(S, "configured", lambda *a, **k: True)
    monkeypatch.setattr(S, "R2", lambda: St())
    monkeypatch.setattr(H, "requests_fetch", lambda: None)
    monkeypatch.setattr(sys, "argv", ["x"])
    for res, code in (({"받음": ["A"], "없음": []}, 0), ({"받음": ["A"], "없음": ["B"], "덮지 않음": ["B"]}, 1)):
        monkeypatch.setattr(O, "run", lambda *a, _r=res, **k: _r)
        assert O.main() == code
