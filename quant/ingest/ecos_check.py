"""DB macro_series에 들어온 한국은행 ECOS 계열이 맞는 통계인지 값을 드러내지 않고 점검한다.

실행: python -m quant.ingest.ecos_check --days 400
읽는 계열: ECOS 4개(ecos.SERIES) + 원/달러 비교용 FRED DEXKOUS. 결과는 ECOS 계열만.
같은 기준일에 발표일이 여러 개면 가장 늦은 release_date 행을 쓴다(quant/detail.py load_inputs와 같은 규칙).

공개 로그 규칙: 출력에는 계열 이름·건수·점검 항목 이름만 쓴다 — 값·날짜·URL·DB 접속 문자열·예외 메시지 본문은 쓰지 않는다.
종료 코드: DATABASE_URL 없음 0, DB 연결 실패 1, 점검 걸린 계열 있음 1(행이 없어 no_rows여도 1), 이상 없음 0, 인자 오류 2.
"""
from __future__ import annotations

import argparse
import functools
import math
import os
from datetime import date
from typing import Callable, Iterable

from . import ecos

# 양 끝 포함은 정상
RANGES: dict[str, tuple[float, float]] = {
    "KR_BASE_RATE": (0.0, 10.0),
    "KR_KTB3Y": (-1.0, 15.0),
    "KR_USDKRW": (500.0, 3000.0),
    "KR_CPI": (50.0, 300.0),
}
FX_GAP = 0.02  # |KR_USDKRW/DEXKOUS − 1| 이 값 초과면 어긋남(정확히 2%는 정상)
FX_MIN_OVERLAP = 5  # 두 계열 모두 행이 있을 때 겹친 날이 이보다 적으면 fx_overlap_short
CPI_YOY_MAX = 0.15  # |올해/전년 − 1| 이 값 초과면 cpi_yoy_jump(정확히 15%는 정상)
RATE_STEP = 0.25  # 기준금리 변화는 이 값의 정수배
FX_REF = "DEXKOUS"
DEFAULT_NAMES: tuple[str, ...] = tuple(ecos.SERIES) + (FX_REF,)
DEFAULT_DAYS = 400
MAX_DAYS = 4000
_TOL = 1e-9

LOAD_SQL = """select distinct on (series, ref_date) series, ref_date, value from macro_series
where series = any(%s) and ref_date >= current_date - %s::int
order by series, ref_date, release_date desc"""


def _clean(rows: Iterable[tuple[date, float]]) -> tuple[list[tuple[date, float]], int]:
    """같은 기준일은 뒤의 것. (기준일 순 정상 값, NaN·무한대 개수)."""
    last: dict[date, float] = {}
    for d, v in rows:
        last[d] = v
    good, bad = [], 0
    for d in sorted(last):
        try:
            x = float(last[d])
        except (TypeError, ValueError):
            bad += 1
            continue
        if math.isfinite(x):
            good.append((d, x))
        else:
            bad += 1
    return good, bad


def _rate_steps(good: list[tuple[date, float]]) -> int:
    n = 0
    for (_, a), (_, b) in zip(good, good[1:]):
        diff = b - a
        if abs(diff - round(diff / RATE_STEP) * RATE_STEP) > _TOL:
            n += 1
    return n


def _year_before(d: date) -> date | None:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 2월 29일
        return None


def _cpi_items(good: list[tuple[date, float]]) -> list[str]:
    items = []
    not_start = sum(1 for d, _ in good if d.day != 1)
    if not_start:
        items.append(f"cpi_not_month_start {not_start}")
    by_date = dict(good)
    jumps = 0
    for d, v in good:
        prev_d = _year_before(d)
        prev = by_date.get(prev_d) if prev_d else None
        if prev is None or prev <= 0:
            continue
        if abs(v / prev - 1) > CPI_YOY_MAX + _TOL:
            jumps += 1
    if jumps:
        items.append(f"cpi_yoy_jump {jumps}")
    return items


def _fx_items(good: list[tuple[date, float]], ref: list[tuple[date, float]]) -> list[str]:
    ref_map = {d: v for d, v in ref if v > 0}
    overlap = [(v, ref_map[d]) for d, v in good if d in ref_map]
    items = []
    gaps = sum(1 for v, r in overlap if abs(v / r - 1) > FX_GAP + _TOL)
    if gaps:
        items.append(f"fx_gap {gaps}/{len(overlap)}")
    if good and ref and len(overlap) < FX_MIN_OVERLAP:
        items.append(f"fx_overlap_short {len(overlap)}")
    return items


def check(series: dict[str, list[tuple[date, float]]]) -> dict[str, list[str]]:
    """입력에 있는 ECOS 계열마다 점검 항목('이름 건수' 문자열) 목록. 이상 없으면 빈 목록. DEXKOUS 키는 만들지 않는다."""
    ref = _clean(series[FX_REF])[0] if FX_REF in series else None
    result: dict[str, list[str]] = {}
    for name, rows in series.items():
        if name not in ecos.SERIES:
            continue
        rows = list(rows)
        if not rows:
            result[name] = ["no_rows"]
            continue
        good, bad = _clean(rows)
        items = []
        if bad:
            items.append(f"bad_value {bad}")
        lo, hi = RANGES[name]
        out_n = sum(1 for _, v in good if not lo <= v <= hi)
        if out_n:
            items.append(f"out_of_range {out_n}")
        if name == "KR_BASE_RATE":
            steps = _rate_steps(good)
            if steps:
                items.append(f"rate_step {steps}")
        elif name == "KR_CPI":
            items += _cpi_items(good)
        elif name == "KR_USDKRW" and ref is not None:
            items += _fx_items(good, ref)
        result[name] = items
    return result


def load(conn, names: list[str], days: int) -> dict[str, list[tuple[date, float]]]:
    """(series, ref_date)마다 가장 늦은 발표일 행 하나, 기준일 순. 행이 없는 이름은 빈 목록."""
    data: dict[str, list[tuple[date, float]]] = {n: [] for n in names}
    with conn.cursor() as cur:
        cur.execute(LOAD_SQL, (list(names), int(days)))
        for s, d, v in cur.fetchall():
            data.setdefault(s, []).append((d, v))
    for rows in data.values():
        rows.sort(key=lambda r: r[0])
    return data


def run(conn, days: int, out: Callable[[str], None] = print, names: Iterable[str] = DEFAULT_NAMES) -> int:
    """점검 걸린 ECOS 계열 수를 돌려준다. 출력은 계열 이름·건수·항목 이름만."""
    names = list(names)
    data = load(conn, names, days)
    targets = [n for n in names if n in ecos.SERIES]
    res = check({n: data.get(n, []) for n in targets} | ({FX_REF: data[FX_REF]} if FX_REF in data else {}))
    flagged = 0
    for n in targets:
        items = res[n]
        cnt = len(data.get(n, []))
        if items:
            flagged += 1
            out(f"{n}: {cnt}건, 점검: {'; '.join(items)}")
        else:
            out(f"{n}: {cnt}건, 이상 없음")
    out(f"합계: 점검 걸린 계열 {flagged}/{len(targets)}")
    return flagged


def _days_arg(text: str) -> int:
    try:
        v = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("정수여야 한다") from None
    if not 1 <= v <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"1~{MAX_DAYS} 사이여야 한다")
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m quant.ingest.ecos_check",
                                 description="DB의 ECOS 계열 값을 점검한다(값·날짜는 출력하지 않음).")
    ap.add_argument("--days", type=_days_arg, default=DEFAULT_DAYS,
                    help=f"점검할 기간(일, 1~{MAX_DAYS}): 기준일 >= 오늘-days. 기본 {DEFAULT_DAYS}")
    a = ap.parse_args(argv)
    out = functools.partial(print, flush=True)
    url = os.environ.get("DATABASE_URL")
    if not url:
        out("DATABASE_URL 없음 → 건너뜀: ecos_check")
        return 0
    try:
        import psycopg
        conn = psycopg.connect(url)
    except Exception as e:  # noqa: BLE001 — 메시지에 접속 문자열이 들 수 있어 종류만
        out(f"DB 연결 실패({type(e).__name__})")
        return 1
    try:
        flagged = run(conn, a.days, out=out)
    except Exception as e:  # noqa: BLE001 — 예외 메시지 본문은 쓰지 않는다
        out(f"점검 실패({type(e).__name__})")
        return 1
    finally:
        conn.close()
    return 1 if flagged else 0


if __name__ == "__main__":
    raise SystemExit(main())
