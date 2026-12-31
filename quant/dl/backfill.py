"""딥러닝 트랙 시세 백필: python -m quant.dl.backfill --batch 40

미국 주식(옛 S&P 500 구성 기호)·ETF 시세 받기는 `us_prices.py`가 한다(한도·차례·R2 `us/`는 거기). 여기는 명령줄과 날짜 계산 도우미만 둔다.
`--batch` = 이번 실행에 물을 요청 수, `--n`은 받기만 하고 쓰지 않는다(예전 워크플로 호환).
"""
from __future__ import annotations

import argparse

import pandas as pd


def _plus(d: str, days: int) -> str:
    return str((pd.Timestamp(d) + pd.Timedelta(days=days)).date())


def _minus(d: str, days: int) -> str:
    return str((pd.Timestamp(d) - pd.Timedelta(days=days)).date())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=40)
    ap.add_argument("--n", type=int, default=200)  # 받기만 하고 쓰지 않음
    a = ap.parse_args()
    from . import us_prices  # probe.py가 이 파일의 _plus·_minus를 쓰므로 서로 import하지 않게 여기서 부른다
    return us_prices.main(a.batch)


if __name__ == "__main__":
    raise SystemExit(main())
