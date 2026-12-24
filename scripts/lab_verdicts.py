"""새 기준 트랙 테스트의 AI 판정을 판정 글에서 읽어 DB(lab_verdicts)에 쌓는다. 화면(lib/labRecordView.ts)이 마지막 판정을 읽는다.

python scripts/lab_verdicts.py check <판정 글> <결과 폴더>   판정 글의 '테스트별 최종 판정' 표에 결과의 테스트가 모두 있는지
python scripts/lab_verdicts.py save                          scripts/lab_verdicts.json + 새 판정 Issue의 표 → DB(이미 있는 줄은 고치지 않음)

판정을 새로 하지 않고 experiments 표는 건드리지 않는다. 읽지 못했거나 형식이 틀리면 나머지를 저장한 뒤 종료 코드 1이다.
형식이 틀린 Issue는 그 번호의 판정을 scripts/lab_verdicts.json에 적으면 다시 읽지 않는다(docs/LAB.md 규칙 8 (26)).
공개 로그에는 건수·테스트 id·Issue 번호·예외 종류 이름만 찍는다(예외 원문에는 접속 정보가 섞일 수 있음).
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

HEADING = "## 테스트별 최종 판정"
VERDICTS = ("후보", "보류", "탈락", "판정 불가")
ID_RE = re.compile(r"TK_(RULE|ML|DL|ETC)_[0-9]+")
RESULT_RE = re.compile(r"track-(TK_.*)-(?:disc|oos)\.json")
REPO_RE = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
REASON_MAX = 200

LABEL = "lab:judgment"
AUTHOR = "github-actions[bot]"
LAST_HAND_ISSUE = 752          # 이 번호까지의 판정은 사람이 lab_verdicts.json에 옮겨 적었다
PER_PAGE = 100
TIMEOUT = 20.0                 # HTTP 호출·DB 접속 시간 제한(초)
ROWS_PATH = Path(__file__).with_name("lab_verdicts.json")

INSERT_SQL = """insert into lab_verdicts (test_id, issue, verdict, reason, judged_at) values (%s, %s, %s, %s, %s)
  on conflict (test_id, issue) do nothing"""
SELECT_SQL = "select test_id, issue, verdict from lab_verdicts"

Row = tuple[str, int, str, str, str]     # test_id, issue, verdict, reason, judged_at


# ---------------------------------------------------------------- 판정 글의 표
_BAR = re.compile(r"(?<!\\)\|")          # 역슬래시가 붙지 않은 막대만 칸을 나눈다


def _cells(line: str) -> list[str]:
    parts = _BAR.split(line)
    if not parts[0].strip():
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return [p.replace("\\|", "|").strip() for p in parts]


def _maybe_verdict(cells: list[str]) -> bool:
    """머리줄이 아니라 (꾸미거나 틀리게 쓴) 판정 줄일 수 있나: 첫 칸이 비었거나 TK_로 시작하거나 숫자가 있음, 어느 칸이든 테스트 id나 판정 값이 있음."""
    return (not cells or not cells[0] or cells[0].startswith("TK_") or re.search(r"[0-9]", cells[0]) is not None
            or any(c in VERDICTS or ID_RE.search(c) for c in cells))


def parse_section(text: str) -> list[tuple[str, str, str]] | None:
    """'테스트별 최종 판정' 표의 (test_id, 판정, 이유) 목록. 제목이 없으면 None, 줄 모양이 틀리거나 판정 줄이 없으면 ValueError(id·줄 번호만)."""
    lines = [line.strip() for line in text.split("\n")]
    starts = [i for i, line in enumerate(lines) if line == HEADING]
    if not starts:
        return None
    if len(starts) > 1:
        raise ValueError(f"{starts[1] + 1}번째 줄: 판정 표 제목이 두 번 있음")
    table: list[tuple[int, list[str]]] = []
    for no, line in enumerate(lines[starts[0] + 1:], starts[0] + 2):
        if line.startswith("## "):
            break
        if _BAR.search(line) or line.startswith("TK_"):
            table.append((no, _cells(line)))
    is_rule = [bool(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells) for _, cells in table]
    # 머리줄은 구분줄 바로 앞의 첫 줄뿐이다. 판정 줄일 수 있으면 버리지 않고 아래에서 판정 줄로 검사한다(틀렸으면 ValueError).
    if len(table) > 1 and is_rule[1]:
        is_rule[0] = not _maybe_verdict(table[0][1])
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for (no, cells), skip in zip(table, is_rule):
        if skip:
            continue
        tid = cells[0] if cells else ""
        if not ID_RE.fullmatch(tid):
            raise ValueError(f"{no}번째 줄: 테스트 id 모양이 틀림")
        if len(cells) != 3:
            raise ValueError(f"{tid}: 칸이 3개가 아님")
        if cells[1] not in VERDICTS:
            raise ValueError(f"{tid}: 모르는 판정 값")
        if not cells[2]:
            raise ValueError(f"{tid}: 이유가 비어 있음")
        if tid in seen:
            raise ValueError(f"{tid}: 같은 id가 두 번 있음")
        seen.add(tid)
        out.append((tid, cells[1], cells[2][:REASON_MAX]))
    if not out:
        raise ValueError(f"{starts[0] + 1}번째 줄: 제목 아래에 판정 줄이 없음")
    return out


# ---------------------------------------------------------------- check
def check(report: Path, results: Path, log: Callable[[str], None] = print) -> int:
    """판정 글의 표에 결과 폴더의 테스트가 모두 있으면 0. 결과나 글을 못 읽었으면 옛 방식으로 보지 않고 1."""
    names = [p.name for p in results.rglob("*") if p.is_file()] if results.is_dir() else []
    if not names:
        log("결과 폴더가 없거나 비어 있음")
        return 1
    try:
        text = report.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        log(f"판정 글을 읽지 못함({type(e).__name__})")
        return 1
    if not text.strip():
        log("판정 글이 비어 있음")
        return 1
    try:
        rows = parse_section(text)
    except ValueError as e:
        log(f"판정 표 형식 오류 — {e}")
        return 1
    need = {m[1] for m in map(RESULT_RE.fullmatch, names) if m}
    if not need:
        log("새 기준 트랙 결과 없음 — 판정 표를 요구하지 않음")
        return 0
    if rows is None:
        log(f"판정 글에 '{HEADING}' 표가 없음")
        return 1
    missing = sorted(need - {r[0] for r in rows})
    if missing:
        log(f"판정 표에 빠진 테스트: {', '.join(missing)}")
        return 1
    log(f"판정 표 확인: 테스트 {len(need)}개 모두 있음")
    return 0


# ---------------------------------------------------------------- save
def _judged_at(value: Any) -> str:
    """시간대가 있는 시각 글자만 받는다(그대로 돌려줌)."""
    if not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is None:
        raise ValueError("판정 시각이 틀림")
    return value


def _is_number(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x > 0


def load_rows(path: Path = ROWS_PATH) -> list[Row]:
    """사람이 옮겨 적은 판정. 한 줄이라도 틀리면 ValueError — 어느 Issue를 건너뛸지 알 수 없다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError("줄 목록이 아님")
    out: list[Row] = []
    for i, r in enumerate(raw, 1):
        if not isinstance(r, dict):
            raise ValueError(f"{i}번째 줄: 형식이 틀림")
        tid, number, verdict, reason = r.get("test_id"), r.get("issue"), r.get("verdict"), r.get("reason")
        if not (isinstance(tid, str) and ID_RE.fullmatch(tid) and _is_number(number) and verdict in VERDICTS
                and isinstance(reason, str) and 0 < len(reason.strip()) and len(reason) <= REASON_MAX):
            raise ValueError(f"{i}번째 줄: 형식이 틀림")
        out.append((tid, number, verdict, reason, _judged_at(r.get("judged_at"))))
    if len({r[:2] for r in out}) != len(out):
        raise ValueError("같은 테스트·Issue가 두 번 있음")
    return out


def http_get(url: str, headers: Mapping[str, str], timeout: float) -> str:
    """성공 응답의 본문. 실패(4xx·5xx·시간 초과)는 예외다."""
    req = urllib.request.Request(url)
    for k, v in headers.items():
        req.add_unredirected_header(k, v)      # 다른 주소로 넘어가면 토큰을 보내지 않는다
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def issue_rows(item: Any, known: set[int]) -> tuple[list[Row], str | None]:
    """Issue 하나의 판정 줄과 문제(없으면 None). 읽을 대상이 아니면 ([], None)."""
    if not isinstance(item, dict) or not _is_number(item.get("number")):
        return [], "모르는 모양의 Issue 항목이 있음"
    number, user = item["number"], item.get("user")
    if number <= LAST_HAND_ISSUE or number in known or "pull_request" in item:
        return [], None
    if not isinstance(user, dict) or user.get("login") != AUTHOR:
        return [], None
    body = item.get("body")
    if not isinstance(body, str) or not body.strip():
        return [], f"#{number}: 글이 비어 있음"
    try:
        parsed = parse_section(body)
    except ValueError as e:
        return [], f"#{number}: 판정 표 형식 오류 — {e}"
    if parsed is None:
        return [], f"#{number}: TK_ 테스트가 있는데 판정 표가 없음" if "TK_" in body else None
    try:
        when = _judged_at(item.get("created_at"))
    except ValueError:
        return [], f"#{number}: 작성 시각을 알 수 없음"
    return [(tid, number, verdict, reason, when) for tid, verdict, reason in parsed], None


def read_issues(env: Mapping[str, str], http: Callable[..., str], known: set[int]) -> tuple[list[Row], list[str]]:
    """라벨이 붙은 새 판정 Issue의 줄과 문제 목록. 중간에 실패해도 그때까지 읽은 줄은 돌려준다."""
    repo = env.get("GITHUB_REPOSITORY") or ""
    if not REPO_RE.fullmatch(repo):
        return [], ["GITHUB_REPOSITORY가 없거나 모양이 틀림"]
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "lab-verdicts"}
    if env.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {env['GH_TOKEN']}"
    rows: list[Row] = []
    problems: list[str] = []
    done = set(known)                          # 쪽을 넘기는 사이 밀려서 두 번 나온 Issue는 한 번만 읽는다
    page = 1
    while True:
        query = urllib.parse.urlencode({"labels": LABEL, "state": "all", "sort": "created", "direction": "asc", "per_page": PER_PAGE, "page": page})
        try:
            items = json.loads(http(f"https://api.github.com/repos/{repo}/issues?{query}", headers, TIMEOUT))
        except Exception as e:  # noqa: BLE001 — 종류만 남기고 원문은 버린다
            return rows, [*problems, f"GitHub 읽기 실패({page}쪽, {type(e).__name__})"]
        if not isinstance(items, list):
            return rows, [*problems, f"GitHub 읽기 실패({page}쪽, 목록이 아님)"]
        if page == 1 and not items:
            return rows, [*problems, "판정 Issue가 0개 — 라벨이나 저장소 이름이 틀림"]
        for item in items:
            got, problem = issue_rows(item, done)
            rows += got
            done.update(r[1] for r in got)
            if problem:
                problems.append(problem)
        if len(items) < PER_PAGE:
            return rows, problems
        page += 1


def _psycopg_connect(url: str) -> Any:
    import psycopg

    return psycopg.connect(url, connect_timeout=int(TIMEOUT))


def write_rows(conn: Any, rows: list[Row]) -> list[str]:
    """없는 줄만 넣고, 커밋한 뒤 다시 읽어 판정이 다르거나 없는 줄을 'id #번호'로 돌려준다."""
    for r in rows:
        conn.execute(INSERT_SQL, r)
    conn.commit()
    saved = {(tid, number): verdict for tid, number, verdict in conn.execute(SELECT_SQL).fetchall()}
    return [f"{r[0]} #{r[1]}" for r in rows if saved.get((r[0], r[1])) != r[2]]


def save(env: Mapping[str, str], http: Callable[..., str] = http_get, connect: Callable[[str], Any] = _psycopg_connect,
         log: Callable[[str], None] = print, path: Path = ROWS_PATH) -> int:
    url = env.get("DATABASE_URL")
    if not url:
        log("DATABASE_URL 없음 — 판정을 저장하지 않음")
        return 0
    try:
        hand = load_rows(path)
    except (OSError, ValueError) as e:
        log(f"scripts/lab_verdicts.json을 읽지 못함({type(e).__name__}) — 저장하지 않음")
        return 1
    fresh, problems = read_issues(env, http, {r[1] for r in hand})
    for p in problems:
        log(p)
    rows = [*hand, *fresh]
    try:
        conn = connect(url)
        try:
            wrong = write_rows(conn, rows)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 — 접속 정보가 섞일 수 있어 종류만 남긴다
        log(f"DB 저장 실패({type(e).__name__})")
        return 1
    if wrong:
        log(f"DB의 판정이 다르거나 없음(고치지 않음): {', '.join(wrong)}")
    log(f"판정 {len(rows)}줄 확인(json {len(hand)}줄, 새 Issue {len(fresh)}줄) · 문제 {len(problems) + len(wrong)}건")
    return 1 if problems or wrong else 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "check":
        return check(Path(argv[1]), Path(argv[2]))
    if argv == ["save"]:
        return save(os.environ)
    print("사용법: lab_verdicts.py check <판정 글> <결과 폴더> | save")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
