"""켄 프렌치 자료 받기: 가짜 응답(zip 안 CSV)만, 인터넷 없음."""
from __future__ import annotations

import io
import json
import zipfile

import pandas as pd
import pytest

from quant.ingest import french as F
from quant.ingest.http import Response

FACTORS = """This file was created by CMPT_ME_BEME_RETS using the 202410 CRSP database.
The 1-month TBill rate data until 202405 are from Ibbotson and Associates Inc.

,Mkt-RF,SMB,HML,RF
192607,    2.96,   -2.56,   -2.43,    0.22
192608,    2.64,   -1.17,    3.82,    0.25
192609,    0.36,   -1.40,    0.13,    0.23

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RF
  1927,   29.47,   -2.46,   -3.75,    3.12

Copyright 2024 Kenneth R. French
"""

INDUSTRY = """  This file was created using the 202410 CRSP database.
  Missing data are indicated by -99.99 or -999.

  Average Value Weighted Returns -- Monthly
,NoDur,Durbl
192607,   1.45,  15.55
192608,   3.97, -99.99

  Average Equal Weighted Returns -- Monthly
,NoDur,Durbl
192607,   0.45,   5.00

  Number of Firms in Portfolios
,NoDur,Durbl
192607,     40,     12

  Value-Weighted Average of BE/ME
,NoDur,Durbl
  1926,   0.81,   0.55
"""

DAILY = """This file was created by CMPT_ME_BEME_RETS_DAILY.

,Mkt-RF,SMB,HML,RF
19260701,    0.10,   -0.25,   -0.27,    0.009
19260702,    0.45,   -0.33,   -0.06,    0.009
"""


def zipped(text: str, name="x.CSV") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0)), text)     # 시각을 고정해 같은 내용 = 같은 바이트
    return b.getvalue()


class MemStore:
    def __init__(self):
        self.j, self.f = {}, {}

    def get_json(self, name, default=None):
        return json.loads(json.dumps(self.j[name])) if name in self.j else default

    def put_json(self, name, obj):
        self.j[name] = json.loads(json.dumps(obj))

    def get_frame(self, name):
        return self.f.get(name)

    def put(self, name, data):
        self.f[name] = data

    def put_frame(self, name, df):
        self.f[name] = df.copy()


def test_parse_factors_monthly_and_annual():
    df = F.parse(FACTORS)
    m = F.wide(df, freq="M")
    assert list(m.columns) == ["HML", "Mkt-RF", "RF", "SMB"] and len(m) == 3
    assert m.loc["1926-07-31", "Mkt-RF"] == pytest.approx(0.0296) and m.index[0] == pd.Timestamp("1926-07-31")
    a = df[df["freq"] == "A"]
    assert a["section"].iloc[0] == "Annual Factors: January-December" and a[a["series"] == "Mkt-RF"]["value"].iloc[0] == pytest.approx(0.2947)
    assert set(df[df["freq"] == "M"]["section"]) == {"main"}                  # 설명 문장은 표 이름이 아니다


def test_parse_industry_sections_and_missing():
    df = F.parse(INDUSTRY)
    vw = F.wide(df, "Average Value Weighted Returns -- Monthly")
    assert vw.loc["1926-07-31", "Durbl"] == pytest.approx(0.1555) and pd.isna(vw.loc["1926-08-31", "Durbl"])     # −99.99는 버린다
    ew = F.wide(df, "Average Equal Weighted Returns -- Monthly")
    assert ew.loc["1926-07-31", "NoDur"] == pytest.approx(0.0045)
    n = F.wide(df, "Number of Firms in Portfolios")
    assert n.loc["1926-07-31", "NoDur"] == 40                                 # 종목 수는 ÷100 하지 않는다
    be = df[df["section"] == "Value-Weighted Average of BE/ME"]
    assert be[be["series"] == "NoDur"]["value"].iloc[0] == pytest.approx(0.81)   # 장부/시가 비율도 그대로


def test_parse_daily():
    d = F.wide(F.parse(DAILY), freq="D")
    assert d.index[1] == pd.Timestamp("1926-07-02") and d.loc["1926-07-02", "Mkt-RF"] == pytest.approx(0.0045)


def test_run_saves_and_skips_missing():
    def fetch(url, params=None, headers=None):
        if "Industry" in url:
            return Response(200, "", zipped(INDUSTRY))
        if "F-F_Research_Data_Factors_CSV" in url:
            return Response(200, "", zipped(FACTORS))
        return Response(404, "not found")
    st, logs = MemStore(), []
    s = F.run(fetch, st, ["F-F_Research_Data_Factors", "10_Industry_Portfolios", "No_Such_File"], log=logs.append, sleep=lambda *_: None, today="2026-12-03")
    assert s["받음"] == 2 and s["건너뜀"] == ["No_Such_File"]
    man = st.get_json("ff/manifest.json")
    assert man["F-F_Research_Data_Factors"]["rows"] == 16 and "Average Value Weighted Returns -- Monthly [M]" in man["10_Industry_Portfolios"]["sections"]
    import hashlib
    assert man["10_Industry_Portfolios"]["sha256"] == hashlib.sha256(zipped(INDUSTRY)).hexdigest() and man["10_Industry_Portfolios"]["vintage"] == "2026-12-03"
    assert st.f["ff/raw/2026-12-03/10_Industry_Portfolios.zip"] == zipped(INDUSTRY)                  # 받은 zip 그대로(판 고정)
    assert F.load(st, "F-F_Research_Data_Factors")["date"].dtype.kind == "M"


def test_file_list_has_core_sets():
    assert "F-F_Research_Data_Factors_daily" in F.FILES and "49_Industry_Portfolios" in F.FILES and "Developed_3_Factors" in F.FILES
    assert F.url("X").endswith("/X_CSV.zip")


def test_list_names_reads_library_links():
    html = ('<a href="ftp/F-F_Research_Data_Factors_CSV.zip">CSV</a> <a href="ftp/F-F_Research_Data_Factors_TXT.zip">TXT</a>'
            '<a href="ftp/Japan_Value_Growth_CSV.zip">CSV</a><a href="FTP/Japan_Value_Growth_CSV.zip">CSV</a>')
    seen = []

    def fetch(u, params=None, headers=None):
        seen.append(u)
        return Response(200, html, html.encode())
    assert F.list_names(fetch) == ["F-F_Research_Data_Factors", "Japan_Value_Growth"]
    assert F.list_names(fetch, "japan") == ["Japan_Value_Growth"]
    assert seen[0] == F.LIBRARY


def test_list_links_reports_txt_only():
    html = ('<a href="ftp/A_CSV.zip">c</a><a href="ftp/A_TXT.zip">t</a><a href="ftp/Japan_Country_TXT.zip">t</a>')
    csv, txt = F.list_links(lambda u, p=None, h=None: Response(200, html, html.encode()))
    assert csv == ["A"] and txt == ["Japan_Country"]


def test_list_links_other_page():
    seen = []
    html = '<a href="../ftp/Japan_Country_CSV.zip">c</a>'

    def fetch(u, p=None, h=None):
        seen.append(u)
        return Response(200, html, html.encode())
    csv, txt = F.list_links(fetch, page="Data_Library/int_country_port_formed.html")
    assert csv == ["Japan_Country"] and seen[0].endswith("/ken.french/Data_Library/int_country_port_formed.html")


def test_list_links_reports_plain_zip_bundles():
    html = '<a href="ftp/F-F_International_Countries.zip">x</a><a href="ftp/A_CSV.zip">c</a>'
    F.list_links(lambda u, p=None, h=None: Response(200, html, html.encode()))
    assert F.list_links.other == ["F-F_International_Countries"]


def test_bundle_members_reads_every_file():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Japan.csv", "a,b\n")
        z.writestr("France.csv", "c,d\n")
    assert F.bundle_members(buf.getvalue()) == {"Japan.csv": "a,b\n", "France.csv": "c,d\n"}
    assert F.bundle_url("F-F_International_Countries").endswith("/ftp/F-F_International_Countries.zip")


DAT = """
       Value-Weight Dollar Returns      All 4 Data Items Not Reqd
                  -- BE/ME --   --- E/P ---
            Mkt   High    Low   High    Low
  198701  -3.48  -0.36  -9.23  -1.21  -6.89
  198702 -99.99   1.00   2.00   3.00   4.00
  198703   1.50  -0.73  -3.57  -3.32  -2.40

       Value-Weight Dollar Returns      All 4 Data Items Reqd
            Mkt   High    Low   High    Low
  198701  -3.00  -0.30  -9.00  -1.00  -6.00
  1987   12.00   1.00   2.00   3.00   4.00
"""


def test_parse_dat_sections_and_missing():
    df = F.parse_dat(DAT)
    nr = df[df["section"].str.endswith("Not Reqd")]
    assert list(nr["value"]) == [-0.0348, 0.015] and set(nr["freq"]) == {"M"}            # −99.99는 버린다
    assert set(df["section"]) == {"Value-Weight Dollar Returns All 4 Data Items Not Reqd", "Value-Weight Dollar Returns All 4 Data Items Reqd"}
    assert df[df["freq"] == "A"]["value"].iloc[0] == pytest.approx(0.12)


def test_parse_bundle_and_run_bundles():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Japan.Dat", DAT)
        z.writestr("Austrlia.Dat", DAT)
    df = F.parse_bundle(buf.getvalue())
    assert set(df["iso"]) == {"JPN", "AUS"} and set(df["series"]) == {"Mkt"}

    class St:
        def __init__(self):
            self.b, self.j, self.f = {}, {}, {}

        def put(self, k, v):
            self.b[k] = v

        def put_json(self, k, v):
            self.j[k] = v

        def get_json(self, k, d=None):
            return self.j.get(k, d)

        def put_frame(self, k, v):
            self.f[k] = v

        def get_frame(self, k):
            return self.f.get(k)
    st = St()
    s = F.run_bundles(lambda u, p=None, h=None: Response(200, "", buf.getvalue()), st, ["F-F_International_Countries"], log=lambda *_: None,
                      sleep=lambda s: None, today="2026-12-03")
    assert s["받음"] == 1 and st.j["ff/manifest.json"]["F-F_International_Countries"]["series"] == 2
    assert "ff/F-F_International_Countries.parquet" in st.f and "ff/raw/2026-12-03/F-F_International_Countries.zip" in st.b


# ---------------------------------------------------------------- 덮어쓰기 보호(가짜 합성 값만)

def fac_text(n: int) -> str:
    rows = [f"{2000 + i // 12}{i % 12 + 1:02d},  1.00, 2.00" for i in range(n)]
    return "설명\n\n,Mkt-RF,SMB\n" + "\n".join(rows) + "\n"


def ff_fetch(texts: dict):
    def fetch(url, params=None, headers=None):
        for name, text in texts.items():
            if f"/{name}_CSV.zip" in url:
                return Response(200, "", zipped(text))
        return Response(404, "not found")
    return fetch


def snap(st: MemStore):
    """저장소 전체 모습(원본 바이트·표·manifest) — 두 시점이 같은지 비교용."""
    return ({k: (v if isinstance(v, bytes) else v.to_csv(index=False)) for k, v in st.f.items()}, json.loads(json.dumps(st.j)))


def go(fetch, st, names, today="2026-12-03"):
    return F.run(fetch, st, names, log=lambda *_: None, sleep=lambda *_: None, today=today)


def test_run_keeps_stored_when_shrunk():
    st = MemStore()
    go(ff_fetch({"F-F_A": fac_text(40)}), st, ["F-F_A"])
    before = snap(st)
    logs = []
    s = F.run(ff_fetch({"F-F_A": fac_text(20)}), st, ["F-F_A"], log=logs.append, sleep=lambda *_: None, today="2026-12-10")
    assert s["받음"] == 0 and s["건너뜀"] == ["F-F_A"] and s["덮지 않음"] == ["F-F_A"]
    assert snap(st) == before and "ff/raw/2026-12-10/F-F_A.zip" not in st.f              # 원본·parquet·manifest 그대로
    assert any("F-F_A: 덮지 않음(" in x for x in logs)


def test_run_shrunk_one_name_others_saved():
    st = MemStore()
    go(ff_fetch({"F-F_A": fac_text(40)}), st, ["F-F_A"])
    s = go(ff_fetch({"F-F_A": fac_text(20), "F-F_B": fac_text(20)}), st, ["F-F_A", "F-F_B"], today="2026-12-10")
    assert s["받음"] == 1 and s["덮지 않음"] == ["F-F_A"] and "ff/F-F_B.parquet" in st.f
    assert len(st.f["ff/F-F_A.parquet"]) == 80 and st.get_json("ff/manifest.json")["F-F_B"]["vintage"] == "2026-12-10"


def test_run_same_response_twice_saves_again():
    st = MemStore()
    f = ff_fetch({"F-F_A": fac_text(40)})
    go(f, st, ["F-F_A"])
    s = go(f, st, ["F-F_A"], today="2026-12-10")
    assert s["받음"] == 1 and "덮지 않음" not in s and "ff/raw/2026-12-10/F-F_A.zip" in st.f
    s = go(ff_fetch({"F-F_A": fac_text(45)}), st, ["F-F_A"], today="2026-12-17")             # 달이 더해지면 저장
    assert s["받음"] == 1 and "덮지 않음" not in s and len(st.f["ff/F-F_A.parquet"]) == 90


def test_run_accepts_after_stored_removed():
    st = MemStore()
    go(ff_fetch({"F-F_A": fac_text(40)}), st, ["F-F_A"])
    del st.f["ff/F-F_A.parquet"]                                                       # 사람이 R2에서 저장본을 지움
    s = go(ff_fetch({"F-F_A": fac_text(20)}), st, ["F-F_A"], today="2026-12-10")
    assert s["받음"] == 1 and "덮지 않음" not in s and len(st.f["ff/F-F_A.parquet"]) == 40


class BadRead(MemStore):
    def get_frame(self, name):
        raise OSError("읽기 실패")


def test_run_get_frame_error_writes_nothing():
    st = BadRead()
    with pytest.raises(OSError):
        go(ff_fetch({"F-F_A": fac_text(40)}), st, ["F-F_A"])
    assert st.f == {} and st.j == {}


def dat_text(n: int) -> str:
    rows = [f"  {2000 + i // 12}{i % 12 + 1:02d}   1.00" for i in range(n)]
    return "       Value-Weight Dollar Returns\n            Mkt\n" + "\n".join(rows) + "\n"


def bundle_fetch(n_by_member: dict):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, n in n_by_member.items():
            z.writestr(name, dat_text(n))
    blob = buf.getvalue()
    return lambda u, p=None, h=None: Response(200, "", blob)


def test_run_bundles_keeps_stored_when_shrunk():
    st = MemStore()
    F.run_bundles(bundle_fetch({"Japan.Dat": 40, "Canada.Dat": 40}), st, ["BUN"], log=lambda *_: None, sleep=lambda *_: None, today="2026-12-03")
    before = snap(st)
    for short in ({"Japan.Dat": 40}, {"Japan.Dat": 40, "Canada.Dat": 20}):         # 나라 하나 빠짐 / 한 나라가 짧아짐
        s = F.run_bundles(bundle_fetch(short), st, ["BUN"], log=lambda *_: None, sleep=lambda *_: None, today="2026-12-10")
        assert s["받음"] == 0 and s["건너뜀"] == ["BUN"] and s["덮지 않음"] == ["BUN"]
        assert snap(st) == before


def test_run_bundles_get_frame_error_writes_nothing():
    st = BadRead()
    with pytest.raises(OSError):
        F.run_bundles(bundle_fetch({"Japan.Dat": 40}), st, ["BUN"], log=lambda *_: None, sleep=lambda *_: None, today="2026-12-03")
    assert st.f == {} and st.j == {}


def test_main_exit_code_french(monkeypatch):
    import sys

    import quant.dl.store as S
    import quant.ingest.http as H
    monkeypatch.setattr(S, "configured", lambda *a, **k: True)
    monkeypatch.setattr(S, "R2", lambda: MemStore())
    monkeypatch.setattr(H, "requests_fetch", lambda: None)
    for argv, fn, res, code in (
        (["x", "--files", "A"], "run", {"받음": 1, "건너뜀": []}, 0),
        (["x", "--files", "A"], "run", {"받음": 1, "건너뜀": ["B"], "덮지 않음": ["B"]}, 1),
        (["x", "--bundles", "A"], "run_bundles", {"받음": 1, "건너뜀": []}, 0),
        (["x", "--bundles", "A"], "run_bundles", {"받음": 1, "건너뜀": ["B"], "덮지 않음": ["B"]}, 1),
    ):
        monkeypatch.setattr(sys, "argv", argv)
        monkeypatch.setattr(F, fn, lambda *a, _r=res, **k: _r)
        assert F.main() == code


def multi_text(series, months=60, years=0, b_months=0) -> str:
    """표 하나(월 수익)에 시리즈 여럿 + 선택: 같은 표 안의 연 줄, 시리즈 하나짜리 둘째 표(종목 수)."""
    def row(d, n_cols):
        return f"{d}," + ",".join("1.00" for _ in range(n_cols))
    out = ["Average Value Weighted Returns -- Monthly", "," + ",".join(series)]
    out += [row(f"{2000 + i // 12}{i % 12 + 1:02d}", len(series)) for i in range(months)]
    out += [row(str(2000 + i), len(series)) for i in range(years)]
    if b_months:
        out += ["", "Number of Firms in Portfolios", f",{series[0]}"] + [row(f"{2000 + i // 12}{i % 12 + 1:02d}", 1) for i in range(b_months)]
    return "\n".join(out) + "\n"


def only_one_group_missing(full: str, short: str):
    """전체 줄 90% 이상·표 전체 기간은 그대로인데 묶음 하나만 빠진 응답 → 덮지 않음, 저장소 그대로, 이유 '빠진 묶음 1개'."""
    st, logs = MemStore(), []
    go(ff_fetch({"F-F_A": full}), st, ["F-F_A"])
    before = snap(st)
    old_rows = len(st.f["ff/F-F_A.parquet"])
    s = F.run(ff_fetch({"F-F_A": short}), st, ["F-F_A"], log=logs.append, sleep=lambda *_: None, today="2026-12-10")
    assert len(F.parse(short)) >= 0.9 * old_rows                                            # 줄 수만으로는 안 걸리는 크기
    assert s["받음"] == 0 and s["덮지 않음"] == ["F-F_A"] and snap(st) == before
    assert any("F-F_A: 덮지 않음(빠진 묶음 1개)" in x for x in logs)


def test_run_keeps_when_one_series_missing():
    names = [f"S{i:02d}" for i in range(20)]
    only_one_group_missing(multi_text(names), multi_text(names[:-1]))                      # 시리즈 20개 중 1개(줄 95%)


def test_run_keeps_when_one_section_missing():
    names = [f"S{i:02d}" for i in range(20)]
    only_one_group_missing(multi_text(names, b_months=2), multi_text(names))              # 같은 이름의 시리즈가 다른 표에도 있는 작은 표 하나


def test_run_keeps_when_one_freq_missing():
    only_one_group_missing(multi_text(["S00"], years=5), multi_text(["S00"]))             # 같은 표 안의 연 줄(빈도 A)만 빠짐


def dat_two(n: int, small: int) -> str:
    rows = lambda k: "\n".join(f"  {2000 + i // 12}{i % 12 + 1:02d}   1.00" for i in range(k))      # noqa: E731
    return f"       Value-Weight Dollar Returns A\n            Mkt\n{rows(n)}\n\n       Value-Weight Dollar Returns B\n            Mkt\n{rows(small)}\n"


def bundle_text_fetch(texts: dict):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, t in texts.items():
            z.writestr(name, t)
    blob = buf.getvalue()
    return lambda u, p=None, h=None: Response(200, "", blob)


def bundle_one_group_missing(full: dict, short: dict):
    st, logs = MemStore(), []
    F.run_bundles(bundle_text_fetch(full), st, ["BUN"], log=lambda *_: None, sleep=lambda *_: None, today="2026-12-03")
    before = snap(st)
    s = F.run_bundles(bundle_text_fetch(short), st, ["BUN"], log=logs.append, sleep=lambda *_: None, today="2026-12-10")
    assert s["받음"] == 0 and s["덮지 않음"] == ["BUN"] and snap(st) == before
    assert any("BUN: 덮지 않음(빠진 묶음 1개)" in x for x in logs)


def test_run_bundles_keeps_when_one_country_missing():
    full = {f"C{i:02d}.Dat": dat_text(40) for i in range(20)}
    short = dict(list(full.items())[:-1])                                                   # 나라 20개 중 1개(줄 95%)
    bundle_one_group_missing(full, short)


def test_run_bundles_keeps_when_one_section_of_a_country_missing():
    full = {f"C{i:02d}.Dat": dat_two(40, 2) if i == 0 else dat_text(40) for i in range(20)}
    short = {**full, "C00.Dat": dat_two(40, 0)}                                            # 나라는 그대로, 그 안의 표 하나만 빠짐
    bundle_one_group_missing(full, short)


def test_run_shrunk_then_normal_saves():
    st = MemStore()
    go(ff_fetch({"F-F_A": fac_text(40)}), st, ["F-F_A"])
    before = snap(st)
    s = go(ff_fetch({"F-F_A": fac_text(20)}), st, ["F-F_A"], today="2026-12-10")
    assert s["덮지 않음"] == ["F-F_A"] and snap(st) == before
    s = go(ff_fetch({"F-F_A": fac_text(41)}), st, ["F-F_A"], today="2026-12-17")             # 이어 정상 응답이면 저장
    assert s["받음"] == 1 and "덮지 않음" not in s and s["건너뜀"] == []
    m = st.get_json("ff/manifest.json")["F-F_A"]
    assert len(st.f["ff/F-F_A.parquet"]) == 82 and m["rows"] == 82 and m["vintage"] == "2026-12-17"
    assert st.f["ff/raw/2026-12-17/F-F_A.zip"] == zipped(fac_text(41)) and "ff/raw/2026-12-10/F-F_A.zip" not in st.f
