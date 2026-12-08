"""설계 S0 문턱 표(LAB.md 규칙 6) — 수익 없이 TE·년수·연 비용·시도 수만으로 '잴 만한 칸'을 거른다.

식은 19차(`quant/forecast/round19.py`의 s0)와 같다:
  bar_raw = expected_max_sr(n, years), bar = max(0.25, bar_raw)
  μ* = bar × TE + 연 비용,  c = min(4%, 정보비율 상한 × TE)  (또는 칸에 직접 준 c)
  통과 = μ* ≤ c
정보비율 상한은 그릇 6개 이상 0.40, 1~5개 0.30. 그릇이 5개 미만이면 계산은 하되 통과시키지 않는다.

명령: python -m quant.lab.s0 <cells.json>  — DB·R2·네트워크·환경변수를 읽지 않는다.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from quant.lab import multitest as MT

FLOOR = 0.25        # 우연 문턱 바닥(연 정보비율)
CAP_MAX = 0.04      # 상한 c의 최댓값(연 4%)
IR_CAP = 0.40       # 그릇 6개 이상에서 고를 때 정보비율 상한
IR_CAP_FEW = 0.30   # 그릇 5개 이하
MIN_VESSELS = 5     # 이보다 적으면 재지 않는다

CLOSE_LINE = "넘는 칸 0개 → 코드를 짜지 않고 닫는다(LAB.md 규칙 6)"


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def ir_cap(n_vessels: int) -> float:
    if isinstance(n_vessels, bool) or not isinstance(n_vessels, int):
        raise ValueError(f"그릇 수(vessels)는 정수여야 합니다: {n_vessels!r}")
    if n_vessels <= 0:
        raise ValueError(f"그릇 수(vessels)는 1 이상이어야 합니다: {n_vessels}")
    return IR_CAP if n_vessels >= 6 else IR_CAP_FEW


def s0(te: float, years: float, cost_ann: float, n: int, *, ir: float = IR_CAP, cap: float | None = None,
       floor: float = FLOOR, cap_max: float = CAP_MAX) -> dict:
    if not _finite(te) or te <= 0:
        raise ValueError(f"TE(te)는 유한하고 0보다 커야 합니다: {te!r}")
    if not _finite(years) or years <= 0:
        raise ValueError(f"년수(years)는 유한하고 0보다 커야 합니다: {years!r}")
    if not _finite(cost_ann) or cost_ann < 0:
        raise ValueError(f"연 비용(cost_ann)은 유한하고 0 이상이어야 합니다: {cost_ann!r}")
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError(f"시도 수(n)는 1 이상의 정수여야 합니다: {n!r}")
    if cap is not None and (not _finite(cap) or cap < 0):
        raise ValueError(f"상한(cap)은 유한하고 0 이상이어야 합니다: {cap!r}")
    if cap is None and (not _finite(ir) or ir < 0):
        raise ValueError(f"정보비율 상한(ir)은 유한하고 0 이상이어야 합니다: {ir!r}")
    bar_raw = MT.expected_max_sr(n, years)
    bar = max(floor, bar_raw)
    mu = bar * te + cost_ann
    if cap is None:
        c, irc = min(cap_max, ir * te), ir
    else:
        c, irc = float(cap), None
    return {"n": n, "te": te, "years": years, "bar": bar, "bar_raw": bar_raw, "cost": cost_ann, "mu_star": mu,
            "cap": c, "ir_cap": irc, "pass": bool(mu <= c)}


REQUIRED = ("id", "years", "te", "cost_ann", "n")


def _row(cell) -> dict:
    if not isinstance(cell, dict):
        raise ValueError(f"칸은 객체(dict)여야 합니다: {cell!r}")
    miss = [k for k in REQUIRED if k not in cell]
    if miss:
        raise ValueError(f"칸 {cell.get('id', '?')}: 필수 필드 없음 {', '.join(miss)}")
    cid = cell["id"]
    has_cap, has_v = cell.get("cap") is not None, cell.get("vessels") is not None
    if has_cap == has_v:
        raise ValueError(f"칸 {cid}: cap과 vessels 중 하나만 주어야 합니다")
    try:
        if has_cap:
            a = s0(cell["te"], cell["years"], cell["cost_ann"], cell["n"], cap=cell["cap"])
        else:
            v = cell["vessels"]
            a = s0(cell["te"], cell["years"], cell["cost_ann"], cell["n"], ir=ir_cap(v))
    except ValueError as e:
        raise ValueError(f"칸 {cid}: {e}") from None
    if has_v and cell["vessels"] < MIN_VESSELS:
        a["pass"] = False
        why = f"그릇 {cell['vessels']}개 < {MIN_VESSELS}"
    elif a["pass"]:
        why = "잰다"
    else:
        why = f"S0 μ* {a['mu_star']:.2%} > c {a['cap']:.2%}"
    return {"id": cid, **a, "why": why}


def rows(cells) -> list[dict]:
    if not isinstance(cells, list):
        raise ValueError("칸 목록(JSON 배열)이어야 합니다")
    return [_row(c) for c in cells]


def table(cells) -> str:
    rs = rows(cells)
    out = ["| 칸 | 년수 | TE | 연 비용 | N | 우연 문턱 | μ* | 상한 c | 결과 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rs:
        out.append(f"| {r['id']} | {r['years']:.2f} | {r['te']:.2%} | {r['cost']:.2%} | {r['n']} | {r['bar']:.2f} | "
                   f"{r['mu_star']:.2%} | {r['cap']:.2%} | {r['why']} |")
    ok = [str(r["id"]) for r in rs if r["pass"]]
    out.append("")
    out.append(f"넘는 칸 {len(ok)}개: {', '.join(ok)}" if ok else CLOSE_LINE)
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("쓰는 법: python -m quant.lab.s0 <cells.json>", file=sys.stderr)
        return 2
    p = Path(args[0])
    try:
        cells = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"파일이 없습니다: {p}", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError) as e:
        print(f"파일을 읽지 못했습니다: {p} ({type(e).__name__})", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"JSON 형식이 틀렸습니다: {p} {e.lineno}줄 {e.colno}칸", file=sys.stderr)
        return 2
    try:
        print(table(cells))
    except (ValueError, TypeError) as e:
        print(f"칸 형식이 틀렸습니다: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
