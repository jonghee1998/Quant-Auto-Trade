"""14차 자료 받기(quant/ingest/oecd.py): 가짜 FRED 응답만, 인터넷 없음."""
from __future__ import annotations

import json

import pandas as pd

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
