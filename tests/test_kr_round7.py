"""한국 7차(설계 #221) — 사건표·잠정실적 목록·슬롯 장부. 합성 자료만(가짜 종목·가짜 고유번호), 인터넷 없음."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from quant.ingest.http import Response


class _Mem:
    def __init__(self):
        self.json, self.frames = {}, {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = json.loads(json.dumps(obj, ensure_ascii=False))

    def get_frame(self, name):
        return self.frames.get(name)

    def put_frame(self, name, df):
        self.frames[name] = df.copy()


def _dart_list(pages: dict, status: str = "000"):
    """corp_code → [제목, 접수일] 목록. 한 장에 2건씩 준다(쪽 넘기기 확인)."""
    calls = []

    def fetch(url, params=None, headers=None):
        calls.append(dict(params or {}))
        assert params["pblntf_ty"] == "I" and params.get("corp_code")
        if status != "000":
            return Response(200, json.dumps({"status": status, "message": "한도"}))
        items = pages.get(params["corp_code"], [])
        if not items:
            return Response(200, json.dumps({"status": "013"}))
        k = int(params["page_no"])
        chunk = items[(k - 1) * 2:k * 2]
        return Response(200, json.dumps({"status": "000", "total_page": (len(items) + 1) // 2,
                                         "list": [{"report_nm": n, "rcept_dt": d} for n, d in chunk]}))
    return fetch, calls


def test_prelim_keeps_only_provisional_earnings_titles_and_pages():
    from quant.kr import events as V
    fetch, calls = _dart_list({"00000001": [("연결재무제표기준영업(잠정)실적(공정공시)", "20120430"), ("주요사항보고서", "20120501"),
                                            ("[기재정정]영업(잠정)실적(공정공시)", "20120502"), ("매출액또는손익구조30%이상변동", "20130201")]})
    d, n = V.prelim_dates(fetch, "가짜키", "00000001", sleep=lambda s: None)
    assert d == ["20120430", "20120502"] and n == 2 and len(calls) == 2


def test_fetch_prelim_resumes_and_marks_companies_without_any():
    from quant.kr import events as V
    st = _Mem()
    fetch, _ = _dart_list({"00000001": [("영업(잠정)실적(공정공시)", "20150430")]})
    res = V.fetch_prelim(fetch, st, "가짜키", ["00000001", "00000002"], log=lambda s: None, sleep=lambda s: None)
    assert res["받은 회사"] == 2 and res["남음"] == 0
    done, dates = V.load_prelim(st)
    assert done == {"00000001", "00000002"} and len(dates["00000001"]) == 1 and "00000002" not in dates
    fetch2, calls2 = _dart_list({})
    V.fetch_prelim(fetch2, st, "가짜키", ["00000001", "00000002"], log=lambda s: None, sleep=lambda s: None)
    assert calls2 == []                                                   # 이미 받은 회사는 다시 묻지 않는다


def test_fetch_prelim_stops_on_quota_without_marking_done():
    from quant.kr import events as V
    st = _Mem()
    fetch, _ = _dart_list({}, status="020")
    res = V.fetch_prelim(fetch, st, "가짜키", ["00000001"], log=lambda s: None, sleep=lambda s: None)
    assert res["멈춤"] == "020" and res["받은 회사"] == 0
