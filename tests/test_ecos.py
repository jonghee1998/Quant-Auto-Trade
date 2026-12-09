"""ECOS 받기·해석(quant/ingest/ecos.py). 합성 응답·가짜 Fetch만 쓰고 인터넷에 접속하지 않는다."""
from datetime import date
from urllib.parse import quote

import pytest

from quant.ingest import ecos
from quant.ingest.http import Response

KEY = "FAKEECOSKEY0123456"


class FakeFetch:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.urls: list[str] = []

    def __call__(self, url, params=None, headers=None):
        self.urls.append(url)
        import json
        return Response(200, json.dumps(self.bodies[len(self.urls) - 1]))


def ok(rows, total=None):
    return {"StatisticSearch": {"list_total_count": len(rows) if total is None else total, "row": rows}}


def no_sleep(_):
    return None


def run(bodies, name="KR_BASE_RATE", start=date(2024, 1, 2), end=date(2024, 1, 10), key=KEY, **kw):
    f = FakeFetch(bodies)
    rows, meta = ecos.fetch_series(f, key, name, start, end, sleep=no_sleep, **kw)
    return f, rows, meta


def test_release_daily():
    assert ecos.release_for("D", date(2024, 1, 31)) == (date(2024, 1, 31), date(2024, 2, 1))


def test_release_monthly_and_december():
    assert ecos.release_for("M", date(2024, 1, 1)) == (date(2024, 1, 1), date(2024, 2, 15))
    assert ecos.release_for("M", date(2024, 12, 1)) == (date(2024, 12, 1), date(2025, 1, 15))


def test_period_monthly_expands_across_year():
    assert ecos.period_for("M", date(2030, 1, 6), date(2030, 1, 15)) == ("202910", "203001")


def test_monthly_fetch_url_start():
    f, _, meta = run([ok([])], name="KR_CPI", start=date(2030, 1, 6), end=date(2030, 1, 15))
    assert "/M/202910/203001/" in f.urls[0]
    assert meta["period"] == ("202910", "203001")


def test_daily_period_not_expanded():
    assert ecos.period_for("D", date(2030, 1, 6), date(2030, 1, 15)) == ("20300106", "20300115")
    f, _, _ = run([ok([])], start=date(2030, 1, 6), end=date(2030, 1, 15))
    assert "/D/20300106/20300115/" in f.urls[0]


def test_rows_shape_daily_and_monthly():
    _, rows, _ = run([ok([{"TIME": "20240102", "DATA_VALUE": "1.5"}])])
    assert rows == [{"series": "KR_BASE_RATE", "ref_date": "2024-01-02", "release_date": "2024-01-03",
                     "value": 1.5, "source": "ecos"}]
    _, rows, _ = run([ok([{"TIME": "202312", "DATA_VALUE": "100.5"}])], name="KR_CPI")
    assert rows[0]["ref_date"] == "2023-12-01" and rows[0]["release_date"] == "2024-01-15"


def test_multiple_pages():
    p1 = ok([{"TIME": "20240102", "DATA_VALUE": "1"}, {"TIME": "20240103", "DATA_VALUE": "2"}], total=3)
    p2 = ok([{"TIME": "20240104", "DATA_VALUE": "3"}], total=3)
    f, rows, meta = run([p1, p2], page_size=2)
    assert len(rows) == 3 and meta["calls"] == 2 and not meta["truncated"]
    assert "/kr/1/2/" in f.urls[0] and "/kr/3/4/" in f.urls[1]


def test_max_calls_truncates():
    p = ok([{"TIME": "20240102", "DATA_VALUE": "1"}], total=10)
    _, rows, meta = run([p, p], page_size=1, max_calls=2)
    assert meta["truncated"] is True and meta["calls"] == 2


def test_info_200_is_empty():
    _, rows, meta = run([{"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}])
    assert rows == [] and meta["rows"] == 0


def test_other_result_code_raises_without_secrets():
    body = {"RESULT": {"CODE": "ERROR-100", "MESSAGE": "SECRETMESSAGE"}}
    with pytest.raises(ecos.EcosError) as ei:
        run([body])
    s = str(ei.value)
    assert "ERROR-100" in s
    for bad in (KEY, "SECRETMESSAGE", "http", "ecos.bok.or.kr"):
        assert bad not in s
    with pytest.raises(ecos.EcosError):
        run([{"RESULT": {"CODE": "INFO-100", "MESSAGE": "x"}}])


def test_drops_bad_value_date_future_and_duplicates():
    rows_in = [
        {"TIME": "20240102", "DATA_VALUE": "1.0"},
        {"TIME": "20240102", "DATA_VALUE": "9.9"},   # 중복
        {"TIME": "20240103", "DATA_VALUE": "-"},     # 숫자 아님
        {"TIME": "20240104", "DATA_VALUE": ""},      # 빔
        {"TIME": "2024-01-05", "DATA_VALUE": "1"},   # 날짜 틀림
        {"TIME": "20240199", "DATA_VALUE": "1"},     # 날짜 틀림
        {"TIME": "20240111", "DATA_VALUE": "1"},     # end(1/10) 뒤
    ]
    _, rows, meta = run([ok(rows_in)])
    assert [r["value"] for r in rows] == [1.0]
    assert meta["duplicates"] == 1 and meta["dropped_bad_value"] == 2
    assert meta["dropped_bad_date"] == 2 and meta["dropped_future"] == 1


def test_key_only_in_url_path():
    f, rows, meta = run([ok([{"TIME": "20240102", "DATA_VALUE": "1"}])])
    assert f"/{KEY}/json/" in f.urls[0]
    assert KEY not in repr(rows) and KEY not in repr(meta)


def test_key_is_encoded():
    key = "AB/CD+EF0123456789"
    f, _, _ = run([ok([])], key=key)
    assert "AB%2FCD%2BEF0123456789" in f.urls[0]
    assert key not in f.urls[0]
    assert f.urls[0].startswith(f"{ecos.BASE_URL}/{quote(key, safe='')}/json/kr/1/1000/")


def test_monthly_lookback_constant():
    assert ecos.MONTHLY_LOOKBACK == 3
