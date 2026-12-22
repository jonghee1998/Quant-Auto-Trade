"""docs/roadmap.json phase 6 note와 docs/PM_HANDOFF.md 표시 확인(status는 단언하지 않음)."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _phase6_note() -> str:
    data = json.loads((ROOT / "docs" / "roadmap.json").read_text(encoding="utf-8"))
    phases = [p for p in data["phases"] if str(p.get("id")) == "6"]
    assert phases, "phase 6 없음"
    return phases[0]["note"]


def _handoff() -> str:
    return (ROOT / "docs" / "PM_HANDOFF.md").read_text(encoding="utf-8")


def test_phase6_note_new_criteria_and_old_marked():
    note = _phase6_note()
    assert "6개월" in note
    assert "옛 기준 기록에만" in note
    assert note.index("6개월") < note.index("옛 기준 기록에만")


def test_handoff_marks_done_files_that_exist():
    text = _handoff()
    for rel in ("quant/kr_calendar.py", "quant/kr/lab.py"):
        assert (ROOT / rel).is_file(), rel
        assert rel in text, rel


def test_handoff_item4_mentions_dev_stdout():
    text = _handoff()
    m = re.search(r"^4\. PM PR.*?(?=^\d+\. |\Z)", text, re.S | re.M)
    assert m, "다음 할 일 4번 없음"
    assert "/dev/stdout" in m.group(0)
