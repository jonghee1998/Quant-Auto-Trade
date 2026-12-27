"""AI 판정 기록(scripts/lab_verdicts.py). 가짜 테스트 id(9xx번)·가짜 Issue 번호·가짜 HTTP와 DB만 쓴다 — 인터넷·DB 없음."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("lab_verdicts", ROOT / "scripts" / "lab_verdicts.py")
LV = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(LV)

HEAD = "## 테스트별 최종 판정"
SECRET = "FAKE-SECRET-TEXT"
WHEN = "2020-03-02T00:00:00Z"


def table(*rows, head=HEAD):
    return "\n".join([head, "", "| 테스트 | 판정 | 이유 |", "|---|---|---|", *rows, ""])


def row(tid="TK_RULE_901", verdict="보류", reason="가짜 이유"):
    return f"| {tid} | {verdict} | {reason} |"


# ---------------------------------------------------------------- parse_section
def test_parse_normal_table():
    text = "결론: 없음\n\n## 실험별 판정\n| TK_RULE_999 | 후보 | 다른 표 |\n\n" + table(
        row(), row("TK_ML_901", "탈락", "짐"), row("TK_DL_901", "판정 불가", "결과 없음"), row("TK_ETC_901", "후보", "이김"))
    assert LV.parse_section(text) == [
        ("TK_RULE_901", "보류", "가짜 이유"), ("TK_ML_901", "탈락", "짐"), ("TK_DL_901", "판정 불가", "결과 없음"), ("TK_ETC_901", "후보", "이김")]


def test_parse_no_heading_is_none():
    assert LV.parse_section("## 실험별 판정\n" + row()) is None
    assert LV.parse_section("") is None
    assert LV.parse_section("### 테스트별 최종 판정\n" + row()) is None


@pytest.mark.parametrize("text", [HEAD, HEAD + "\n\n표 없음\n", table(), table() + "## 다음\n" + row()],
                         ids=["heading-only", "prose", "header-only", "rows-in-next-section"])
def test_parse_heading_without_rows_is_error(text):
    with pytest.raises(ValueError):
        LV.parse_section(text)


def test_parse_stops_at_next_heading():
    text = table(row()) + "### 작은 제목\n" + row("TK_ML_901") + "\n## 다음 라운드\n" + row("TK_DL_901", "모름", "")
    assert [r[0] for r in LV.parse_section(text)] == ["TK_RULE_901", "TK_ML_901"]


@pytest.mark.parametrize("bad", [
    row(verdict="통과"), row(verdict="**탈락**"), row(verdict=""), row(verdict="판정불가"),
    row("TK_FOO_901"), row("TK_RULE_"), row("TK_RULE_9x"), row("tk_rule_901"), row("RULE_901"), row(""), row("TK_RULE_901, TK_RULE_902"),
    row("`TK_RULE_901`"), row("**TK_RULE_901**"),
    "| TK_RULE_901 | 보류 |", "| TK_RULE_901 | 보류 | 이유 | 하나 더 |", row(reason="왼쪽 | 오른쪽"), "TK_RULE_901은 보류", "| TK_RULE_901 |",
    row(reason=""), row(reason="   "),
    row("TK_ML_901", "탈락"),                                            # 앞 줄과 같은 id
])
def test_parse_rejects_bad_rows(bad):
    good = row("TK_ML_901")
    assert len(LV.parse_section(table(good))) == 1
    with pytest.raises(ValueError):
        LV.parse_section(table(good, bad))
    with pytest.raises(ValueError):
        LV.parse_section(table(bad, good))


def test_parse_two_sections_is_error():
    with pytest.raises(ValueError):
        LV.parse_section(table(row()) + "## 다른 절\n\n" + table(row("TK_ML_901")))


def test_parse_first_row_before_separator_is_not_swallowed():
    text = f"{HEAD}\n{row()}\n|---|---|---|\n{row('TK_ML_901')}\n"
    assert [r[0] for r in LV.parse_section(text)] == ["TK_RULE_901", "TK_ML_901"]
    # id와 판정 값이 둘 다 틀린 줄도 머리줄로 보고 조용히 버리지 않는다
    for first in (row("`TK_RULE_901`"), row("RULE_901"), row("**TK_RULE_901**", "**탈락**"), row("`TK_RULE_901`", "떨어짐"),
                  row("룰", "TK_RULE_901 떨어짐"), row("룰", "떨어짐", "TK_RULE_901은 짐"), row("RULE_901", "떨어짐"), row("tk_rule_901", "떨어짐"),
                  row("TK\\_RULE\\_901", "떨어짐"), row("TK_ML_", "떨어짐"), row("가짜 이름", "탈락"), "|", "||", row("", "떨어짐")):
        with pytest.raises(ValueError):
            LV.parse_section(f"{HEAD}\n{first}\n|---|---|---|\n{row('TK_ML_901')}\n")
    head = "| 테스트(TK_…) | 판정(후보/보류/탈락/판정 불가) | 이유(한 줄) |\n|:---|:---:|---:|"
    assert len(LV.parse_section(f"{HEAD}\n{head}\n{row()}\n")) == 1


def test_parse_error_message_has_no_reason_text():
    for bad in (row(verdict=SECRET), row(SECRET), f"| TK_RULE_901 | 보류 | {SECRET} | 넷 |", row("TK_ML_901", "탈락", SECRET)):
        with pytest.raises(ValueError) as e:
            LV.parse_section(table(row("TK_ML_901"), bad))
        assert SECRET not in str(e.value) and re.search(r"TK_\w+_901|\d+번째 줄", str(e.value))


def test_parse_crlf_and_indent():
    text = table(row(), row("TK_ML_901", "탈락"))
    want = LV.parse_section(text)
    assert len(want) == 2
    assert LV.parse_section(text.replace("\n", "\r\n")) == want
    assert LV.parse_section("\n".join(f"   {line}  " for line in text.split("\n"))) == want
    assert LV.parse_section(text.replace("| ", "|   ").replace(" |", "\t|")) == want


def test_parse_reason_text_rules():
    def reason(r):
        return LV.parse_section(table(row(reason=r)))[0][2]
    assert reason("가" * 200) == "가" * 200
    assert reason("가" * 201) == "가" * 200
    assert reason("왼쪽 \\| 오른쪽") == "왼쪽 | 오른쪽"
    assert reason("끝 \\|") == "끝 |"
    assert reason("\\|" * 201) == "|" * 200                              # 막대로 바꾼 뒤 자른다
    assert reason("가설 '낫다'가 \"틀림\"") == "가설 '낫다'가 \"틀림\""


# ---------------------------------------------------------------- check
def make(tmp_path, files, text):
    out = tmp_path / "lab-results"
    for f in files:
        p = out / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8")
    report = tmp_path / "judge.md"
    if text is not None:
        report.write_text(text, encoding="utf-8")
    return ["check", str(report), str(out)]


RESULTS = ["11/track-TK_RULE_901-disc.json", "track-TK_RULE_901-oos.json", "11/deep/track-TK_ML_901-oos.json"]


def test_check_needs_every_result_id(tmp_path, capsys):
    both = table(row(), row("TK_ML_901", "탈락"))
    assert LV.main(make(tmp_path, RESULTS, both)) == 0
    capsys.readouterr()
    assert LV.main(make(tmp_path, RESULTS, table(row()))) == 1
    out = capsys.readouterr().out
    assert "TK_ML_901" in out and "TK_RULE_901" not in out
    assert LV.main(make(tmp_path, RESULTS, table(row("TK_ML_901")))) == 1
    assert "TK_RULE_901" in capsys.readouterr().out
    # 결과에 없는 테스트가 표에 더 있어도 된다
    assert LV.main(make(tmp_path, RESULTS, table(row(), row("TK_ML_901"), row("TK_DL_901")))) == 0


def test_check_missing_or_empty_inputs_fail(tmp_path, capsys):
    good = table(row(), row("TK_ML_901"))
    cases = {"no-dir": ([], good), "no-report": (RESULTS, None), "empty-report": (RESULTS, ""),
             "old-no-report": (["11/forecast-dev.json"], None), "old-empty-report": (["11/forecast-dev.json"], ""),
             "old-blank-report": (["11/forecast-dev.json"], " \r\n\n")}
    for name, (files, text) in cases.items():
        d = tmp_path / name
        d.mkdir()
        assert LV.main(make(d, files, text)) == 1, name
        assert capsys.readouterr().out.strip(), name
    empty = tmp_path / "empty"
    (empty / "lab-results" / "11").mkdir(parents=True)                   # 폴더만 있고 파일 0개
    assert LV.main(make(empty, [], good)) == 1
    assert capsys.readouterr().out.strip()


def test_check_unreadable_report_fails(tmp_path, capsys):
    argv = make(tmp_path, ["11/forecast-dev.json"], "x")
    Path(argv[1]).write_bytes(b"\xff\xfe\xfa")
    assert LV.main(argv) == 1
    assert "UnicodeDecodeError" in capsys.readouterr().out


def test_check_old_style_results_do_not_need_table(tmp_path):
    old = ["11/forecast-dev.json", "11/forecast-dev.md"]
    assert LV.main(make(tmp_path, old, "결론: 없음\n## 실험별 판정\n")) == 0
    assert LV.main(make(tmp_path, old, table(row(verdict="모름")))) == 1


@pytest.mark.parametrize("text", ["결론: 없음\nTK_RULE_901 탈락\n", table(), table(row(), row()), table(row(verdict="모름")), table(row("`TK_RULE_901`"))])
def test_check_table_missing_or_broken_fails(tmp_path, text, capsys):
    assert LV.main(make(tmp_path, ["11/track-TK_RULE_901-disc.json"], text)) == 1
    assert capsys.readouterr().out.strip()


# ---------------------------------------------------------------- save
class FakeDb:
    """lab_verdicts 표 하나. 커밋해야 남고, fail에 든 단계에서 예외를 낸다."""

    def __init__(self, rows=(), fail=()):
        self.rows, self.fail, self.pending, self.writes = {(r[0], r[1]): tuple(r[2:]) for r in rows}, set(fail), {}, []
        self.closed = 0

    def connect(self, url):
        assert url == "TEST01"
        if "connect" in self.fail:
            raise ConnectionError(SECRET)
        self.pending = {}
        return self

    def execute(self, sql, params=None):
        q = " ".join(sql.split())
        if q.startswith("insert into lab_verdicts"):
            if "insert" in self.fail:
                raise RuntimeError(SECRET)
            assert q == ("insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values (%s, %s, %s, %s, %s) "
                         "on conflict (test_id, issue) do nothing")
            self.writes.append((params[0], params[1]))
            key = (params[0], params[1])
            if key not in self.rows and key not in self.pending:
                self.pending[key] = tuple(params[2:])
            return self
        assert q == "select test_id, issue, verdict from lab_verdicts"
        if "select" in self.fail:
            raise TimeoutError(SECRET)
        return self

    def commit(self):
        if "commit" in self.fail:
            raise OSError(SECRET)
        self.rows.update(self.pending)
        self.pending = {}

    def fetchall(self):
        if "lost" in self.fail:
            return []
        return [(t, i, v[0]) for (t, i), v in self.rows.items()]

    def close(self):
        self.closed += 1


def issue(number, body=None, login="github-actions[bot]", **more):
    return {"number": number, "body": table(row()) if body is None else body, "user": {"login": login}, "created_at": WHEN, **more}


JSON_ROWS = [{"test_id": "TK_RULE_901", "issue": 640, "verdict": "보류", "judged_at": WHEN, "reason": "가짜 이유"},
             {"test_id": "TK_ML_901", "issue": 9050, "verdict": "탈락", "judged_at": WHEN, "reason": "가짜 이유"}]
JSON_KEYS = {("TK_RULE_901", 640), ("TK_ML_901", 9050)}


class Run:
    """save를 가짜 HTTP·DB로 한 번 돌린 결과."""

    def __init__(self, tmp_path, pages, db=None, env=None, json_text=None, page_size=100):
        self.db, self.calls, self.logs = db or FakeDb(), [], []
        path = tmp_path / "lab_verdicts.json"
        path.write_text(json.dumps(JSON_ROWS) if json_text is None else json_text, encoding="utf-8")

        def http(url, headers, timeout):
            self.calls.append((url, headers, timeout))
            n = int(re.search(r"[?&]page=(\d+)", url)[1])
            page = pages[n - 1] if n <= len(pages) else []
            if isinstance(page, Exception):
                raise page
            return page if isinstance(page, str) else json.dumps(page)

        base = {"DATABASE_URL": "TEST01", "GITHUB_REPOSITORY": "fake-owner/fake-repo"}
        self.code = LV.save({**base, **(env or {})}, http=http, connect=self.db.connect, log=self.logs.append, path=path)
        self.keys, self.out = set(self.db.rows), "\n".join(self.logs)
        assert SECRET not in self.out and "TEST01" not in self.out and "가짜 이유" not in self.out


def test_save_new_issue_rows(tmp_path):
    body = "### 판정\n\n" + table(row(), row("TK_DL_901", "탈락", "가짜 이유"))
    r = Run(tmp_path, [[issue(9001, body)]])
    assert r.code == 0, r.out
    assert r.keys == JSON_KEYS | {("TK_RULE_901", 9001), ("TK_DL_901", 9001)}
    assert r.db.rows[("TK_DL_901", 9001)] == ("탈락", "가짜 이유", WHEN)
    assert r.db.rows[("TK_ML_901", 9050)] == ("탈락", "가짜 이유", WHEN)
    assert r.db.closed == 1


def test_save_request_shape(tmp_path):
    r = Run(tmp_path, [[issue(9001)]], env={"GH_TOKEN": SECRET})
    (url, headers, timeout), = r.calls
    assert url.startswith("https://api.github.com/repos/fake-owner/fake-repo/issues?")
    for part in ("labels=lab%3Ajudgment", "state=all", "per_page=100", "page=1"):
        assert part in re.split(r"[?&]", url), part
    assert headers["Authorization"] == f"Bearer {SECRET}" and 0 < timeout <= 60
    for env in ({}, {"GH_TOKEN": ""}):
        assert "Authorization" not in Run(tmp_path, [[issue(9001)]], env=env).calls[0][1]


def test_save_ignores_other_issues(tmp_path):
    broken = table(row(verdict="모름"))                                   # 읽었다면 1로 끝난다
    others = [issue(9002, broken, login="someone"), {**issue(9003, broken), "user": None}, issue(9004, broken, pull_request={"url": "x"}),
              issue(752, broken), issue(640, broken), issue(9050, broken)]
    r = Run(tmp_path, [[*others, issue(753)]])
    assert r.code == 0, r.out
    assert r.keys == JSON_KEYS | {("TK_RULE_901", 753)}


def test_save_reads_next_page(tmp_path):
    first = [issue(9100 + i, "옛 방식 판정") for i in range(100)]
    r = Run(tmp_path, [first, [issue(9201)]])
    assert r.code == 0, r.out
    assert ("TK_RULE_901", 9201) in r.keys and len(r.calls) == 2
    # 정확히 100개면 다음 쪽이 비어 있어도 실패가 아니다
    r = Run(tmp_path, [first])
    assert r.code == 0 and len(r.calls) == 2


def test_save_reads_every_page(tmp_path):
    """앞의 두 쪽이 꽉 차고 201개째가 새 판정이어도 읽는다(두 쪽에서 멈추지 않음)."""
    full = [[issue(start + i, "옛 방식 판정") for i in range(100)] for start in (9100, 9200)]
    r = Run(tmp_path, [*full, [issue(9301)]])
    assert r.code == 0, r.out
    assert r.keys == JSON_KEYS | {("TK_RULE_901", 9301)} and len(r.calls) == 3


def test_save_header_like_bad_row_is_not_dropped(tmp_path):
    for first in (row("**TK_RULE_901**", "**탈락**"), row("`TK_RULE_901`", "떨어짐")):
        body = f"{HEAD}\n{first}\n|---|---|---|\n{row('TK_ML_902')}\n"
        r = Run(tmp_path, [[issue(9001, body), issue(9002)]])
        assert r.code == 1 and "9001" in r.out
        assert r.keys == JSON_KEYS | {("TK_RULE_901", 9002)}


def test_save_second_page_failure_keeps_first_page(tmp_path):
    first = [issue(9001), *(issue(9100 + i, "옛 방식 판정") for i in range(99))]
    for bad in (TimeoutError(SECRET), {"message": SECRET}, "<html>"):
        r = Run(tmp_path, [first, bad])
        assert r.code == 1
        assert r.keys == JSON_KEYS | {("TK_RULE_901", 9001)}


@pytest.mark.parametrize("page, word", [
    (ConnectionError(SECRET), "ConnectionError"), (TimeoutError(SECRET), "TimeoutError"), ({"message": SECRET}, "목록이 아님"), ("null", "목록이 아님"),
    ("<html>", "JSONDecodeError"), ("", "JSONDecodeError"), ([], "0개")], ids=["error", "timeout", "dict", "null", "html", "blank", "none"])
def test_save_github_failures_keep_json_rows(tmp_path, page, word):
    r = Run(tmp_path, [page])
    assert r.code == 1 and word in r.out
    assert r.keys == JSON_KEYS


def test_save_bad_issue_saves_rest_and_fails(tmp_path):
    no_table = "TK_RULE_901은 떨어졌다"
    for bad, word in ((issue(9001, no_table), "9001"), (issue(9001, table(row(), row())), "9001"), (issue(9001, table()), "9001"),
                      ({**issue(9001), "created_at": None}, "9001"), ({**issue(9001), "created_at": "어제"}, "9001"),
                      (None, ""), ({"title": "가짜"}, ""), ({**issue(9001), "number": "9001"}, "")):
        for page in ([bad, issue(9002)], [issue(9002), bad]):
            r = Run(tmp_path, [page])
            assert r.code == 1 and word in r.out, bad
            assert r.keys == JSON_KEYS | {("TK_RULE_901", 9002)}, bad


def test_save_null_or_blank_body_fails_after_saving_rest(tmp_path):
    for body in (None, "", " \r\n"):
        r = Run(tmp_path, [[{**issue(9001), "body": body}, issue(9002)]])
        assert r.code == 1 and "9001" in r.out
        assert r.keys == JSON_KEYS | {("TK_RULE_901", 9002)}


def test_save_old_style_judgment_is_skipped(tmp_path):
    r = Run(tmp_path, [[issue(9001, "결론: 없음\n## 실험별 판정\n| R9_FAKE | 탈락 | 가짜 이유 |")]])
    assert r.code == 0, r.out
    assert r.keys == JSON_KEYS


def test_save_without_repository_saves_json_and_fails(tmp_path):
    for repo in ("", "fake-repo", "fake owner/x?y"):
        r = Run(tmp_path, [[issue(9001)]], env={"GITHUB_REPOSITORY": repo})
        assert r.code == 1 and r.calls == [] and "GITHUB_REPOSITORY" in r.out
        assert r.keys == JSON_KEYS


def test_save_without_database_url_is_zero(tmp_path):
    r = Run(tmp_path, [[issue(9001)]], env={"DATABASE_URL": ""})
    assert (r.code, r.calls, r.keys, len(r.logs)) == (0, [], set(), 1)


@pytest.mark.parametrize("step, kind", [("connect", "ConnectionError"), ("insert", "RuntimeError"), ("commit", "OSError"), ("select", "TimeoutError")])
def test_save_db_failures_log_kind_only(tmp_path, step, kind):
    r = Run(tmp_path, [[issue(9001)]], db=FakeDb(fail=[step]))
    assert r.code == 1 and kind in r.out
    assert (r.keys == set()) is (step != "select")
    assert r.db.closed == (0 if step == "connect" else 1)


def test_save_existing_different_verdict_is_kept_and_fails(tmp_path):
    old = ("TK_RULE_901", 9001, "탈락", "먼저 적은 이유", WHEN)
    r = Run(tmp_path, [[issue(9001)]], db=FakeDb([old]))
    assert r.code == 1 and "TK_RULE_901" in r.out and "9001" in r.out
    assert r.db.rows[("TK_RULE_901", 9001)] == ("탈락", "먼저 적은 이유", WHEN)
    assert JSON_KEYS <= r.keys


def test_save_missing_after_write_fails(tmp_path):
    r = Run(tmp_path, [[issue(9001)]], db=FakeDb(fail=["lost"]))
    assert r.code == 1 and "TK_ML_901 #9050" in r.out


def test_save_twice_changes_nothing(tmp_path):
    db = FakeDb()
    assert Run(tmp_path, [[issue(9001)]], db=db).code == 0
    before = dict(db.rows)
    assert Run(tmp_path, [[issue(9001)]], db=db).code == 0
    assert db.rows == before and len(before) == 3


def test_save_same_issue_on_two_pages_is_once(tmp_path):
    first = [*(issue(9100 + i, "옛 방식 판정") for i in range(99)), issue(9001)]
    r = Run(tmp_path, [first, [issue(9001), issue(9201)]])
    assert r.code == 0, r.out
    assert r.db.writes.count(("TK_RULE_901", 9001)) == 1 and ("TK_RULE_901", 9201) in r.keys


@pytest.mark.parametrize("text", [
    "{", "{}", "[]", json.dumps([None]), json.dumps([{**JSON_ROWS[0], "verdict": "통과"}]), json.dumps([{**JSON_ROWS[0], "test_id": "TK_FOO_1"}]),
    json.dumps([{**JSON_ROWS[0], "issue": 0}]), json.dumps([{**JSON_ROWS[0], "issue": True}]), json.dumps([{**JSON_ROWS[0], "reason": ""}]),
    json.dumps([{**JSON_ROWS[0], "judged_at": "2020-03-02"}]), json.dumps([JSON_ROWS[0], JSON_ROWS[0]])])
def test_save_broken_json_file_saves_nothing(tmp_path, text):
    r = Run(tmp_path, [[issue(9001)]], json_text=text)
    assert r.code == 1 and r.out and r.keys == set() and r.calls == []


def test_http_get_uses_timeout_and_hides_token_on_redirect(monkeypatch):
    seen = {}

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return "[]".encode()

    def urlopen(req, timeout=None):
        seen.update(req=req, timeout=timeout)
        return Answer()

    monkeypatch.setattr(LV.urllib.request, "urlopen", urlopen)
    assert LV.http_get("https://api.github.com/x", {"Authorization": "Bearer FAKE", "Accept": "a/b"}, 20) == "[]"
    assert seen["timeout"] == 20
    assert "Authorization" in seen["req"].unredirected_hdrs and "Authorization" not in seen["req"].headers


# ---------------------------------------------------------------- 명령·자료 파일
def test_main_unknown_command_fails():
    for argv in ([], ["nope"], ["check"], ["check", "a"], ["save", "x"]):
        assert LV.main(argv) != 0, argv


def test_top_level_imports_are_standard_library():
    import ast
    import sys
    tree = ast.parse((ROOT / "scripts" / "lab_verdicts.py").read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom)}
    assert names and names <= set(sys.stdlib_module_names)


def test_json_file_is_23_registered_rows():
    from quant.lab.track.spec import REGISTRY
    rows = json.loads((ROOT / "scripts" / "lab_verdicts.json").read_text(encoding="utf-8"))
    assert len(rows) == 23
    assert len({(r["test_id"], r["issue"]) for r in rows}) == 23
    assert {r["test_id"] for r in rows} <= set(REGISTRY)
    assert len(LV.load_rows(ROOT / "scripts" / "lab_verdicts.json")) == 23
