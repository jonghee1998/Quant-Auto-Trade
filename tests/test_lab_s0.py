"""설계 S0 문턱 표 도구(quant/lab/s0.py) — 19차 s0와 같은 결과, 수익 없음, 합성 값만."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from quant.forecast import round19 as R19
from quant.lab import s0 as S

ROOT = Path(__file__).resolve().parents[1]


def test_constants_match_round19():
    assert S.FLOOR == R19.S0_FLOOR
    assert S.CAP_MAX == R19.S0_CAP
    assert S.IR_CAP == R19.IR_CAP
    assert S.IR_CAP_FEW == R19.IR_CAP_FEW
    assert S.MIN_VESSELS == R19.S2_MIN_BOWLS


@pytest.mark.parametrize("n", [1, 3, 25, 673])
@pytest.mark.parametrize("years", [4.25, 20, 73])
@pytest.mark.parametrize("ir", [0.40, 0.30])
@pytest.mark.parametrize("te,cost", [(0.05, 0.004), (0.12, 0.011), (0.02, 0.0)])
def test_same_as_round19(n, years, ir, te, cost):
    assert S.s0(te, years, cost, n, ir=ir) == R19.s0(te, years, cost, n, ir)


def test_ir_cap_bounds():
    assert S.ir_cap(5) == 0.30
    assert S.ir_cap(1) == 0.30
    assert S.ir_cap(6) == 0.40
    assert S.ir_cap(7) == R19.ir_cap(7)
    with pytest.raises(ValueError):
        S.ir_cap(0)
    with pytest.raises(ValueError):
        S.ir_cap(-1)


def test_mu_star_equal_cap_passes():
    # n=1 → bar 0.25; te 0.10 → μ* = 0.025 + 0.005 = 0.03; cap 직접 0.03
    a = S.s0(0.10, 10, 0.005, 1, cap=0.03)
    assert math.isclose(a["mu_star"], 0.03)
    b = S.s0(0.10, 10, 0.005, 1, cap=a["mu_star"])
    assert b["mu_star"] == b["cap"] and b["pass"] is True


def test_n1_floor():
    a = S.s0(0.05, 20, 0.0, 1)
    assert a["bar_raw"] == 0.0 and a["bar"] == 0.25


def test_direct_cap():
    a = S.s0(0.05, 20, 0.002, 3, cap=0.015)
    assert a["cap"] == 0.015 and a["ir_cap"] is None
    assert a["pass"] is (a["mu_star"] <= 0.015)


@pytest.mark.parametrize("kw", [
    dict(te=0, years=10, cost_ann=0.0, n=3),
    dict(te=float("nan"), years=10, cost_ann=0.0, n=3),
    dict(te=0.05, years=-1, cost_ann=0.0, n=3),
    dict(te=0.05, years=10, cost_ann=-0.01, n=3),
    dict(te=0.05, years=10, cost_ann=float("inf"), n=3),
    dict(te=0.05, years=10, cost_ann=0.0, n=0),
    dict(te=0.05, years=10, cost_ann=0.0, n=2.5),
])
def test_bad_input(kw):
    with pytest.raises(ValueError):
        S.s0(**kw)


BASE = {"id": "TEST01", "years": 20, "te": 0.05, "cost_ann": 0.002, "n": 3}


def test_cells_cap_vessels_rules():
    with pytest.raises(ValueError):
        S.rows([BASE | {"cap": 0.02, "vessels": 7}])
    with pytest.raises(ValueError):
        S.rows([dict(BASE)])
    with pytest.raises(ValueError):
        S.rows([{"id": "TEST02", "te": 0.05, "cost_ann": 0.0, "n": 1, "cap": 0.02}])
    with pytest.raises(ValueError):
        S.rows([BASE | {"te": 0, "cap": 0.02}])


def test_rows_vessels_and_why():
    r6, r5, r4 = S.rows([BASE | {"vessels": 6}, BASE | {"id": "TEST02", "vessels": 5}, BASE | {"id": "TEST03", "vessels": 4}])
    assert r6["ir_cap"] == 0.40 and r5["ir_cap"] == 0.30
    assert {k: r6[k] for k in r6 if k not in ("id", "why")} == R19.s0(0.05, 20, 0.002, 3, 0.40)
    assert r6["why"] == ("잰다" if r6["pass"] else f"S0 μ* {r6['mu_star']:.2%} > c {r6['cap']:.2%}")
    assert r4["pass"] is False and r4["why"] == "그릇 4개 < 5"
    bad = S.rows([BASE | {"id": "TEST09", "te": 0.20, "cost_ann": 0.03, "n": 673, "cap": 0.04}])[0]
    assert bad["pass"] is False and bad["why"].startswith("S0 μ* ") and "> c 4.00%" in bad["why"]


def test_table_zero_and_one_pass():
    fail = BASE | {"id": "TEST09", "te": 0.20, "cost_ann": 0.03, "n": 673, "cap": 0.04}
    t0 = S.table([fail])
    assert t0.splitlines()[0].startswith("| 칸 | 년수 | TE |")
    assert t0.splitlines()[-1] == S.CLOSE_LINE
    ok = BASE | {"id": "TEST01", "te": 0.05, "cost_ann": 0.0, "n": 1, "cap": 0.04}  # μ* 1.25% ≤ 4%
    t1 = S.table([fail, ok])
    assert t1.splitlines()[-1] == "넘는 칸 1개: TEST01"


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "quant.lab.s0", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_cli_ok(tmp_path):
    p = tmp_path / "cells.json"
    p.write_text(json.dumps([BASE | {"vessels": 7}, BASE | {"id": "TEST02", "te": 0.2, "cost_ann": 0.03, "n": 673, "cap": 0.04}]),
                 encoding="utf-8")
    r = run_cli(str(p))
    assert r.returncode == 0, r.stderr
    assert "| 칸 | 년수 | TE | 연 비용 | N | 우연 문턱 | μ* | 상한 c | 결과 |" in r.stdout


def test_cli_errors(tmp_path):
    r = run_cli(str(tmp_path / "없는파일.json"))
    assert r.returncode == 2 and "Traceback" not in r.stderr and r.stderr.strip()
    bad = tmp_path / "bad.json"
    bad.write_text("[{", encoding="utf-8")
    r = run_cli(str(bad))
    assert r.returncode == 2 and "Traceback" not in r.stderr and r.stderr.strip()
    shape = tmp_path / "shape.json"
    shape.write_text(json.dumps([BASE]), encoding="utf-8")
    r = run_cli(str(shape))
    assert r.returncode == 2 and "Traceback" not in r.stderr


def test_no_external_access_in_source():
    src = (ROOT / "quant" / "lab" / "s0.py").read_text(encoding="utf-8")
    for bad in ("os.environ", "psycopg", "requests", "urllib"):
        assert bad not in src
