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


# ── Step 5: 못 읽은 쪽수·잘린 목록은 실패 ───────────────────────────────────────
def r(day, v="1"):
    return {"TIME": f"202401{day:02d}", "DATA_VALUE": v}


def raw_ok(total, row="__none__"):
    body = {"StatisticSearch": {"list_total_count": total}}
    if row != "__none__":
        body["StatisticSearch"]["row"] = row
    return body


@pytest.mark.parametrize("bad", ["__none__", None, "abc", -1, True, 1.5, "-1", "1.5", ""])
def test_total_count_must_be_nonnegative_int(bad):
    body = {"StatisticSearch": {"row": [r(2)]}}
    if bad != "__none__":
        body["StatisticSearch"]["list_total_count"] = bad
    with pytest.raises(ecos.EcosError, match="^응답 형식$"):
        run([body])
    _, rows, _ = run([raw_ok("2", [r(2), r(3)])])
    assert len(rows) == 2


@pytest.mark.parametrize("row", ["__none__", None, []])
def test_first_page_zero_total_is_empty_ok(row):
    _, rows, meta = run([raw_ok(0, row)])
    assert rows == [] and meta["rows"] == 0


@pytest.mark.parametrize("row", ["__none__", None, [], {"TIME": "20240102"}, ["글자"], [r(2), "글자"]])
def test_positive_total_requires_nonempty_dict_rows(row):
    with pytest.raises(ecos.EcosError, match="^응답 형식$"):
        run([raw_ok(1, row)])


def _page(days, total):
    return raw_ok(total, [r(d) for d in days])


def test_second_page_info_200_is_truncated_list():
    with pytest.raises(ecos.EcosError, match="^목록이 잘림$"):
        run([_page([2, 3], 4), {"RESULT": {"CODE": "INFO-200", "MESSAGE": "x"}}], page_size=2)


def test_second_page_zero_total_is_truncated_list():
    p1 = raw_ok(1500, [r(2)] * 1000)
    with pytest.raises(ecos.EcosError, match="^목록이 잘림$"):
        run([p1, raw_ok(0)])


def test_total_shrinking_is_truncated_list():
    p1 = raw_ok(1500, [r(2)] * 1000)
    with pytest.raises(ecos.EcosError, match="^목록이 잘림$"):
        run([p1, raw_ok(1200, [r(3)])])


def test_short_final_rows_is_truncated_list():
    with pytest.raises(ecos.EcosError, match="^목록이 잘림$"):
        run([_page([2, 3], 4), _page([4], 4)], page_size=2)


def test_total_growing_is_ok():
    p1 = raw_ok(1500, [r(2)] * 1000)
    p2 = raw_ok(1600, [r(3)] * 600)
    _, rows, meta = run([p1, p2])
    assert meta["calls"] == 2 and not meta["truncated"] and len(rows) == 2


def test_dropped_rows_still_count_as_received():
    bad = [r(2, "-"), {"TIME": "2024-01-05", "DATA_VALUE": "1"}, r(3), r(3)]
    _, rows, meta = run([raw_ok(4, bad)])
    assert len(rows) == 1 and meta["dropped_bad_value"] == 1 and meta["duplicates"] == 1


def test_max_calls_skips_row_count_check():
    p = raw_ok(10, [r(2)])
    _, _, meta = run([p, p], page_size=1, max_calls=2)
    assert meta["truncated"] is True and meta["calls"] == 2


def test_result_code_outside_shape_is_fixed_text():
    long_code = f"긴 글 {KEY} http://ecos.bok.or.kr " * 3
    for code in (long_code, "info-100", "ERROR-12345", "E-1", None, 7, "INFO-1\n"):
        with pytest.raises(ecos.EcosError) as ei:
            run([{"RESULT": {"CODE": code, "MESSAGE": "m"}}])
        assert str(ei.value) == "ecos 코드 형식 밖"
    with pytest.raises(ecos.EcosError, match="^ecos ERROR-300$"):
        run([{"RESULT": {"CODE": "ERROR-300"}}])


def test_docs_mention_truncation_and_handoff():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    src = (root / "docs/DATA_SOURCES.md").read_text(encoding="utf-8")
    sec = src.split("## ECOS(한국은행)", 1)[1].split("\n## ", 1)[0]
    assert "목록이 잘림" in sec
    hand = (root / "docs/PM_HANDOFF.md").read_text(encoding="utf-8")
    state = hand.split("## 현재 상태", 1)[1].split("\n## ", 1)[0]
    assert any("ECOS" in ln and "TK_GATES" in ln for ln in state.splitlines())
