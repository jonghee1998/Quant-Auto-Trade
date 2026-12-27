"""OpenDART 공시 목록 쪽 넘기기(list_rows·ListWalk, kr_filings·revisions.filings·events.prelim_dates).
가짜 fetch와 합성 값만 쓴다(인터넷 없음)."""
import json
from datetime import date
from pathlib import Path

import pytest

from quant.ingest import dart as D
from quant.ingest import filings as F
from quant.ingest.http import HttpError, Response
from quant.kr import events as V
from quant.kr import revisions as R

FAKE_KEY = "FAKEKEY-0000-TEST"
LEAK_MSG = "가짜 안내 비밀문구"
LEAK_TITLE = "합성 유출제목"
NO_SLEEP = lambda s: None  # noqa: E731
QUIET = lambda s: None  # noqa: E731
BGN = ("20200101", "20110101")   # 가짜 응답이 자료를 주는 시작일(그 밖의 창은 013)
NONE_013 = {"status": "013", "message": LEAK_MSG}


# ── list_rows ────────────────────────────────────────────────────────────────
def _valid(**over):
    d = {"status": "000", "list": [{"rcept_no": "R1"}], "total_page": 1, "total_count": 1}
    d.update(over)
    return {k: v for k, v in d.items() if v is not ...}


@pytest.mark.parametrize("bad", [..., None, [], ["글자"], "글자", {"a": 1}, [{"a": 1}, "글자"], [None]])
def test_list_rows_rejects_bad_list(bad):
    with pytest.raises(HttpError, match="목록 모양 이상"):
        D.list_rows(_valid(list=bad))


@pytest.mark.parametrize("key", ["total_page", "total_count"])
@pytest.mark.parametrize("bad", [..., None, 0, -1, "abc", True, False, 1.5, 2.0, "", " ", "0", "-1", "1.5", " 2", "²"])
def test_list_rows_rejects_bad_totals(key, bad):
    with pytest.raises(HttpError, match="목록 모양 이상"):
        D.list_rows(_valid(**{key: bad}))


def test_list_rows_rejects_non_dict():
    for bad in (None, [], "x"):
        with pytest.raises(HttpError, match="목록 모양 이상"):
            D.list_rows(bad)


def test_list_rows_accepts_numeric_strings():
    items, tp, tc = D.list_rows(_valid(total_page="2", total_count="3"))
    assert items == [{"rcept_no": "R1"}] and (tp, tc) == (2, 3)
    assert D.list_rows(_valid(total_page=10 ** 12, total_count=str(10 ** 12)))[1:] == (10 ** 12, 10 ** 12)


# ── 세 곳이 같은 경우 표 ─────────────────────────────────────────────────────
def _page(n, first, tp, tc, **over):
    """n개 항목(접수번호는 first부터 이어짐). over의 값이 ...이면 그 키를 뺀다."""
    items = [{"rcept_no": f"2020010200{first + i:04d}", "corp_code": "00000001", "stock_code": "TEST01",
              "rcept_dt": "20200102", "report_nm": "영업(잠정)실적(공정공시)", "corp_cls": "Y"} for i in range(n)]
    d = {"status": "000", "message": "정상", "total_page": tp, "total_count": tc, "list": items}
    d.update(over)
    return {k: v for k, v in d.items() if v is not ...}


def _fetch(pages):
    calls = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        calls.append(p)
        body = pages.get(int(p["page_no"]), NONE_013) if p["bgn_de"] in BGN else NONE_013
        return Response(200, json.dumps(body))
    fetch.calls = calls
    return fetch


class _Cache:
    def __init__(self):
        self.json = {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = obj


def _run_kr(fetch):
    rows, meta = F.kr_filings(fetch, FAKE_KEY, date(2020, 1, 1), date(2020, 1, 31), kinds={"A": "정기"}, sleep=NO_SLEEP)
    return len(rows)


def _run_rev(fetch):
    return len(R.filings(fetch, FAKE_KEY, 2020, 2020, log=QUIET, sleep=NO_SLEEP))


def _run_prelim(fetch):
    return len(V.prelim_dates(fetch, FAKE_KEY, "00000001", sleep=NO_SLEEP)[0])


RUNNERS = {"kr_filings": _run_kr, "revisions.filings": _run_rev, "events.prelim_dates": _run_prelim}

# (이름, 쪽들, 기대) — 기대: int = 받은 항목 수로 성공, "cut"·"shape" = 실패 종류
CASES = [
    ("1쪽 013은 빈 결과", {}, 0),
    ("2쪽 013은 실패", {1: _page(2, 0, 2, 4)}, "cut"),
    ("개수는 찼는데 total_page 2이고 2쪽이 013이면 실패", {1: _page(2, 0, 2, 2)}, "cut"),
    ("개수는 맞고 total_page만 줄면 실패", {1: _page(2, 0, 3, 4), 2: _page(2, 2, 2, 4)}, "cut"),
    ("2쪽 total_page 키 없음은 실패", {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 4, total_page=...)}, "shape"),
    ("2쪽 total_count 키 없음은 실패", {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 4, total_count=...)}, "shape"),
    ("2쪽에서 total_page가 줄면 실패", {1: _page(2, 0, 3, 6), 2: _page(2, 2, 2, 6)}, "cut"),
    ("2쪽에서 total_count가 줄면 실패", {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 3)}, "cut"),
    ("1쪽에서 total_count 키 없음은 실패", {1: _page(2, 0, 2, 4, total_count=...)}, "shape"),
    ("마지막 쪽까지 받은 수가 total_count보다 1 적으면 실패", {1: _page(2, 0, 2, 5), 2: _page(2, 2, 2, 5)}, "cut"),
    ("한 쪽짜리가 total_count보다 1 적으면 실패", {1: _page(2, 0, 1, 3)}, "cut"),
    ("받는 동안 total_page 2→3, total_count도 늘면 성공",
     {1: _page(2, 0, 2, 4), 2: _page(2, 2, 3, 6), 3: _page(2, 4, 3, 6)}, 6),
    ("total_count만 늘고 받은 수가 맞으면 성공", {1: _page(2, 0, 2, 4), 2: _page(3, 2, 2, 5)}, 5),
    ("받은 수 = total_count면 성공", {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 4)}, 4),
    ("받은 수가 total_count보다 많으면 성공", {1: _page(2, 0, 2, 3), 2: _page(2, 2, 2, 3)}, 4),
    ("숫자 문자열 total_page·total_count는 성공", {1: _page(1, 0, "2", "2"), 2: _page(1, 1, "2", "2")}, 2),
]
CASE_IDS = [c[0] for c in CASES]


def _fails(runner, fetch):
    """실패하면 (예외 종류 이름, 메시지)를 돌려준다."""
    try:
        runner(fetch)
    except (HttpError, F.FilingsError) as e:
        return type(e).__name__, str(e)
    return None


@pytest.mark.parametrize("name,pages,expect", CASES, ids=CASE_IDS)
@pytest.mark.parametrize("target", list(RUNNERS))
def test_walk_cases(target, name, pages, expect):
    fetch = _fetch(pages)
    if isinstance(expect, int):
        assert RUNNERS[target](fetch) == expect
        return
    err = _fails(RUNNERS[target], fetch)
    assert err is not None, "잘린·이상한 목록이 성공으로 끝났다"
    kind, msg = err
    assert kind == ("FilingsError" if target == "kr_filings" else "HttpError")
    assert ("잘림" if expect == "cut" else "모양 이상") in msg
    assert "status" not in msg


def test_page_one_013_is_empty():
    for target, run in RUNNERS.items():
        fetch = _fetch({})
        assert run(fetch) == 0
        assert [c["page_no"] for c in fetch.calls if c["bgn_de"] in BGN] == [1]
    assert R.list_page(_fetch({}), FAKE_KEY, "20200101", "20200331", None, 1) == {"list": [], "total_page": 0}


def test_list_page_013_on_page_two_is_cut():
    with pytest.raises(HttpError) as ei:
        R.list_page(_fetch({}), FAKE_KEY, "20200101", "20200331", None, 2)
    assert str(ei.value) == "opendart/list: 목록이 잘림"


def test_list_page_status_message_format_is_kept():
    bad = lambda url, params=None, headers=None, timeout=None: Response(200, json.dumps({"status": "020", "message": LEAK_MSG}))  # noqa: E731
    with pytest.raises(HttpError) as ei:
        R.list_page(bad, FAKE_KEY, "20200101", "20200331", None, 1)
    assert str(ei.value) == "opendart/list: status 020"


# ── 호출 상한 ────────────────────────────────────────────────────────────────
def test_kr_max_calls_skips_count_check():
    fetch = _fetch({p: _page(1, p, 5, 500) for p in range(1, 6)})
    rows, meta = F.kr_filings(fetch, FAKE_KEY, date(2020, 1, 1), date(2020, 1, 31), kinds={"A": "정기"},
                              max_calls=2, sleep=NO_SLEEP)
    assert meta["truncated"] is True and len(rows) == 2 and meta["calls"] == 2


# ── revisions.filings 캐시 ───────────────────────────────────────────────────
def test_revisions_filings_failed_year_not_cached():
    cache = _Cache()
    cut = {1: _page(2, 0, 2, 5), 2: _page(2, 2, 2, 5)}
    with pytest.raises(HttpError, match="목록이 잘림"):
        R.filings(_fetch(cut), FAKE_KEY, 2020, 2020, log=QUIET, sleep=NO_SLEEP, cache=cache)
    assert cache.json == {}
    good = {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 4)}
    rows = R.filings(_fetch(good), FAKE_KEY, 2020, 2020, log=QUIET, sleep=NO_SLEEP, cache=cache)
    assert len(rows) == 4 and len(cache.json[f"{R.CACHE}-2020.json"]) == 4


# ── events.fetch_prelim ──────────────────────────────────────────────────────
class _Mem:
    def __init__(self):
        self.json = {}

    def get_json(self, name, default=None):
        return self.json.get(name, default)

    def put_json(self, name, obj):
        self.json[name] = json.loads(json.dumps(obj, ensure_ascii=False))


def _by_corp(table):
    """corp_code → 쪽 번호 → 응답. 없으면 013. 물은 (회사, 쪽)을 calls에 모은다."""
    calls = []

    def fetch(url, params=None, headers=None, timeout=None):
        p = dict(params or {})
        calls.append((p["corp_code"], int(p["page_no"])))
        return Response(200, json.dumps(table.get(p["corp_code"], {}).get(int(p["page_no"]), NONE_013)))
    fetch.calls = calls
    return fetch


def test_fetch_prelim_truncated_company_is_not_done():
    st = _Mem()
    good = {1: _page(1, 0, 1, 1)}
    cut = {1: _page(2, 0, 2, 4)}                       # 2쪽이 없다(013)
    res = V.fetch_prelim(_by_corp({"00000001": good, "00000002": cut}), st, FAKE_KEY, ["00000001", "00000002"],
                         log=QUIET, sleep=NO_SLEEP)
    prog = st.json[f"{V.ROOT}/prelim-progress.json"]
    assert res["실패(다음에 다시)"] == 1 and res["멈춤"] is None and res["받은 회사"] == 1
    assert prog["done"] == ["00000001"] and prog["fail"] == 1
    # 다음 실행은 잘린 회사만 다시 묻는다
    fetch2 = _by_corp({"00000002": {1: _page(2, 0, 2, 4), 2: _page(2, 2, 2, 4)}})
    res2 = V.fetch_prelim(fetch2, st, FAKE_KEY, ["00000001", "00000002"], log=QUIET, sleep=NO_SLEEP)
    assert {c for c, _ in fetch2.calls} == {"00000002"} and res2["받은 회사"] == 2 and res2["실패(다음에 다시)"] == 0
    assert st.json[f"{V.ROOT}/prelim-progress.json"]["done"] == ["00000001", "00000002"]


# ── 오류 메시지에 응답 글·제목·키가 없다 ─────────────────────────────────────
def _leaky(pages):
    def titled(body):
        for it in body.get("list", []):
            it["report_nm"] = LEAK_TITLE
        return dict(body, message=f"{LEAK_MSG} {FAKE_KEY}")
    return _fetch({k: titled(v) for k, v in pages.items()})


def _assert_no_leak(text):
    for bad in (LEAK_MSG, LEAK_TITLE, FAKE_KEY, "TEST01", "oapi", "http"):
        assert bad not in text


def test_errors_do_not_leak_message_title_or_key():
    one_page = _page(2, 0, 2, 4)
    scenarios = {
        "stop": lambda: _fetch({1: dict(_page(1, 0, 1, 1), status="020", message=f"{LEAK_MSG} {FAKE_KEY}")}),
        "shape": lambda: _leaky({1: _page(2, 0, 2, 4, total_count=...)}),
        "cut": lambda: _leaky({1: one_page}),
        "short": lambda: _leaky({1: _page(2, 0, 1, 3)}),
    }
    for name, make in scenarios.items():
        for label, call in (("list_page", lambda f: R.list_page(f, FAKE_KEY, "20200101", "20200331", None, 1)),
                            ("kr_filings", _run_kr)):
            if label == "list_page" and name in ("cut", "short"):
                continue   # 쪽 넘기기 검사는 list_page 밖(ListWalk)에서 한다
            err = _fails(call, make())
            assert err is not None, (label, name)
            _assert_no_leak(err[1])
    # list_page: 2쪽 013(message 글이 붙은)도 고정 문구
    err = _fails(lambda f: R.list_page(f, FAKE_KEY, "20200101", "20200331", None, 2), _fetch({}))
    assert err is not None and "잘림" in err[1]
    _assert_no_leak(err[1])
    # 알 수 없는 status 값도 글이 아니라 '형식 밖'만 남는다
    weird = _fetch({1: {"status": f"{LEAK_MSG}", "message": FAKE_KEY}})
    err = _fails(_run_kr, weird)
    assert err[1] == "opendart status 형식 밖"
    _assert_no_leak(err[1])


# ── 문서 ─────────────────────────────────────────────────────────────────────
def test_docs_mention_total_count():
    text = (Path(__file__).resolve().parent.parent / "docs" / "DATA_SOURCES.md").read_text(encoding="utf-8")
    section = text.split("## 공시 목록(filings)")[1].split("\n## ")[0]
    assert "total_count" in section and "목록이 잘림" in section and "목록 모양 이상" in section
