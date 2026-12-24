"""판정 지시(.github/workflows/lab-fable.yml)대로 쓴 글을 읽는 코드(scripts/lab_verdicts.py)가 실제로 읽는지.

글자 비교가 아니라 지시에서 표 모양을 꺼내 parse_section에 넣고, 글을 올리는 단계(Post)의 셸을 가짜 gh로 실제로 돌린다.
가짜 결과 파일만 쓴다 — 인터넷·DB·AI 없음.
"""
import importlib.util
import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("lab_verdicts", ROOT / "scripts" / "lab_verdicts.py")
LV = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(LV)
FABLE = (ROOT / ".github" / "workflows" / "lab-fable.yml").read_text(encoding="utf-8")


def prompt_of(yml: str) -> list[str]:
    """judge 잡의 지시 글 줄."""
    judge = yml.split("\n  design:\n")[0]
    body = re.search(r"^          prompt: \|\n(.*?)^          claude_args:", judge, re.S | re.M)
    assert body, "판정 지시를 찾지 못함"
    return textwrap.dedent(body[1]).split("\n")


def written_as_told(yml: str) -> str:
    """지시 그대로 쓴 글: 제목부터 설명 괄호 앞까지의 줄 + 지시의 예시 줄."""
    lines = prompt_of(yml)
    start = lines.index(LV.HEADING)
    note = next(i for i in range(start, len(lines)) if lines[i].startswith("("))
    example = re.search(r"정확히 한 줄: `([^`]+)`", "\n".join(lines[note:]))
    assert example, "예시 줄이 없음"
    return "\n".join([*lines[start:note], example[1]])


def allowed_verdicts(yml: str) -> tuple[str, ...]:
    m = re.search(r"판정 칸은 (.+?) 중 하나만", "\n".join(prompt_of(yml)))
    assert m, "판정 값 안내가 없음"
    return tuple(m[1].split("·"))


def head_ok(yml: str) -> bool:
    lines = prompt_of(yml)
    at = lines.index(LV.HEADING)
    return lines[at + 1:at + 3] == ["| 테스트 | 판정 | 이유 |", "|---|---|---|"]


def readable(yml: str) -> bool:
    try:
        return head_ok(yml) and LV.parse_section(written_as_told(yml)) == [("TK_ML_1", "탈락", "짧은 이유")] and allowed_verdicts(yml) == LV.VERDICTS
    except (AssertionError, ValueError):
        return False


def test_text_written_as_told_is_read():
    assert head_ok(FABLE)
    assert LV.parse_section(written_as_told(FABLE)) == [("TK_ML_1", "탈락", "짧은 이유")]
    assert allowed_verdicts(FABLE) == LV.VERDICTS


@pytest.mark.parametrize("old, new", [
    ("            |---|---|---|\n", ""),                                                        # 구분줄 빠짐
    ("| 테스트 | 판정 | 이유 |", "| 테스트 | 이름 | 판정 | 이유 |"),                               # 머리줄 칸 수(구분줄과 어긋남)
    ("`| TK_ML_1 | 탈락 | 짧은 이유 |`", "`| 탈락 | TK_ML_1 | 짧은 이유 |`"),                      # 예시 칸 순서
    ("            ## 테스트별 최종 판정\n", "            ## 테스트별 판정\n"),                      # 제목
    ("후보·보류·탈락·판정 불가 중", "후보·탈락·판정 불가 중"),                                     # 판정 값
])
def test_changed_shape_is_caught(old, new):
    assert FABLE.count(old) == 1, old
    assert not readable(FABLE.replace(old, new))


@pytest.mark.parametrize("name, value", [("HEADING", "## 테스트별 최종 판정표"), ("VERDICTS", ("후보", "탈락", "판정 불가"))])
def test_changed_reader_is_caught(monkeypatch, name, value):
    assert readable(FABLE)
    monkeypatch.setattr(LV, name, value)
    assert not readable(FABLE)


# ---------------------------------------------------------------- 글을 올리는 단계
def post_shell() -> str:
    judge = FABLE.split("\n  design:\n")[0]
    return textwrap.dedent(judge.split("      - name: Post\n")[1].split("        run: |\n")[1])


def run_post(tmp_path, report: str | None, results: list[str]):
    """Post 단계를 그대로 돌려 (종료 코드, 올라간 글 또는 None). gh는 불린 인자만 적는 가짜."""
    (tmp_path / ".orch").mkdir()
    (tmp_path / "lab-results" / "901").mkdir(parents=True)
    for name in results:
        (tmp_path / "lab-results" / "901" / name).write_text("{}", encoding="utf-8")
    if report is not None:
        (tmp_path / ".orch" / "LAB_JUDGE.md").write_text(report, encoding="utf-8")
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gh").write_text('#!/bin/sh\necho "$@" >> "$GH_LOG"\n', encoding="utf-8")
    (fake / "gh").chmod(0o755)
    env = {"PATH": f"{fake}:{os.environ['PATH']}", "GH_LOG": str(tmp_path / "gh.log"), "GITHUB_REPOSITORY": "fake/fake", "RUNS": "901", "LC_ALL": "C.UTF-8"}
    r = subprocess.run(["bash", "-e", "-c", post_shell()], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    log = tmp_path / "gh.log"
    if "issue create" not in (log.read_text(encoding="utf-8") if log.exists() else ""):
        return r.returncode, None
    return r.returncode, (tmp_path / ".orch" / "issue.md").read_text(encoding="utf-8")


def saved(body: str):
    """올라간 글을 저장(ingest의 save)이 읽은 결과: (판정이 들어가는 테스트, 문제)."""
    rows, problem = LV.issue_rows({"number": 9001, "user": {"login": LV.AUTHOR}, "body": body, "created_at": "2020-03-02T00:00:00Z"}, set())
    return [r[0] for r in rows], problem


GOOD = "결론: 없음\n## 실험별 판정\n| TK_ML_1 | 탈락 | 짐 |\n"
TOLD = GOOD + written_as_told(FABLE) + "\n"
ONE, TWO, OLD, GATES = ["track-TK_ML_1-oos.json"], ["track-TK_ML_1-oos.json", "track-TK_ML_2-disc.json"], ["forecast-dev.json"], ["track-gates.json"]


@pytest.mark.parametrize("report, results, code, tests, clean", [
    (TOLD, ONE, 0, ["TK_ML_1"], True),                                              # 지시대로
    (TOLD, TWO, 1, ["TK_ML_1"], True),                                              # 한 테스트가 빠짐 — 적힌 줄은 저장되고, 빠진 것은 올릴 때 알린다
    (TOLD, [], 1, ["TK_ML_1"], True),                                               # 결과를 못 받음 — 확인할 수 없어 실패, 글은 그대로
    (GOOD, ONE, 1, [], False),                                                      # 표 없음
    (GOOD + LV.HEADING + "\n", ONE, 1, [], False),                                  # 제목만
    ("결론: 없음\n", OLD, 0, [], True),                                             # 옛 방식 실험
    ("결론: TK_ML_1과 비교하면 짐\n## 다음 라운드\n- ids=TK_GATES\n", OLD, 0, [], True),    # 옛 방식 글에 나온 TK_ 이름
    ("결론: TK_GATES 관문에서 TK_ML_1 통과\n", GATES, 0, [], True),                  # 관문만 돈 실행
])
def test_post_step_and_save(tmp_path, report, results, code, tests, clean):
    got, body = run_post(tmp_path, report, results)
    assert got == code
    assert body is not None, "확인에 걸려도 글은 올린다"
    found, problem = saved(body)
    assert (found, problem is None) == (tests, clean)
    if got == 0:
        assert problem is None, "올릴 때 통과한 글은 저장 때도 문제가 없다"


def test_post_without_report(tmp_path):
    assert run_post(tmp_path, None, ONE) == (1, None)


def test_post_keeps_track_report_as_written(tmp_path):
    _, body = run_post(tmp_path, TOLD, ONE)
    assert body.endswith(TOLD)
