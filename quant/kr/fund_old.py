"""2015년 이전 한국 재무를 무료로 구할 수 있나 — **자료 관문만**(판정 #170 '다음 라운드' 2번). 수익은 계산하지 않는다.

배경: OpenDART의 재무 API(주요계정·전체 재무제표)는 2015 사업연도부터만 준다(분기는 2016부터). 그래서 5차(설계 #159)에서 실적·가치 바구니를
2010~2019로 재지 못했다(쓸 수 있는 구간 31달). 남은 무료 경로는 **정기보고서에 붙은 XBRL 원본 파일**(`fnlttXbrl.xml`, 접수번호로 받는다)이다.
이 파일은 그 경로가 옛 보고서에도 열려 있는지, 주요 계정(매출·영업이익·순이익·자본·자산)이 들어 있는지,
그리고 **나중에 사라진 회사**의 것도 살아남은 회사만큼 받아지는지를 표본으로 잰다. 관문: 주요 계정 비율 80% 이상, 사라진·살아남은 회사의 차이 10%p 이하.

1차 측정(실행 46417718867, 미달)을 보고 고친 것 — 관문의 숫자(10%p·80%)는 그대로 두고, **재는 대상을 실험이 실제로 쓰는 재무로 맞췄다**.
1차를 본 뒤에 정한 것이므로 같은 실행에서 1차와 같은 방식의 숫자('1차처럼 전부')도 함께 낸다:
- 관문은 **접수한 달에 상장 중이었고 실험의 후보 크기**(시가총액 1000억·하루 평균 거래대금 5억 이상 — `experiments.UNIV`, 5차의 2010~2019 측정과 같은 값)인
  회사의 보고서로 본다. 상장폐지 뒤·상장 전에 낸 보고서나 후보 문턱 아래 회사의 재무는 실험이 쓰지 않는다(5차 G3도 생존 편향을 후보로 쟀다).
  나머지 층도 따로 센다(버리지 않는다).
- 보고서 코드를 기간의 '달'로만 정해 12월 결산이 아닌 회사는 틀린 코드로 물었을 수 있다 → 보고서 종류와 결산월로 정하고,
  '없음'이면 다른 코드로도 물어 그렇게 받은 건수를 따로 적는다.
- ZIP 안 첫 인스턴스 문서만 봤다 → 전부 합쳐 본다.
- 키·호출 한도·점검 같은 오류 응답을 '파일 없음'으로 세지 않는다 — 그런 응답이 오면 멈추고 관문을 판정하지 않는다.
- 참고로 금융업(KSIC 64~66, 손익 계정 이름이 달라 주요 계정 맞춤이 낮게 나올 수 있다)을 뺀 숫자도 낸다. 실험은 금융업을 빼지 않으므로 관문은 아니다.

`python -m quant.kr.fund_backfill --year 2012`처럼 2015 전 연도를 주면 이 점검이 돈다. 2015년부터는 `--reports 0 --companies 0 --year 2017`
(받지 않고 그 해 접수분으로 점검만 — API가 주는 시기와 견줄 때). 로그에는 건수·비율·표준 요소 이름만 남긴다(회사 이름·종목코드·고유번호 없음).
"""
from __future__ import annotations

import hashlib
import io
import math
import re
import time
import zipfile
from collections import Counter
from xml.etree import ElementTree as ET

from quant.ingest.http import Fetch, HttpError, get_bytes

from . import revisions as R
from . import xbrl as X

BASE = "https://opendart.fss.or.kr/api"
REPRT = {"03": "11013", "06": "11012", "09": "11014", "12": "11011"}     # 12월 결산일 때 보고서 기간의 달 → 보고서 코드
CODES = ("11011", "11012", "11013", "11014")                             # 사업·반기·1분기·3분기
KINDS = ("사업보고서", "반기보고서", "분기보고서")
FIN = ("64", "65", "66")                                                 # 금융·보험업(KSIC 앞 두 자리). 지주회사(64992)도 여기 든다
SIZE = {"min_mcap": 1e11, "min_value": 5e8}                              # 실험의 후보 문턱(experiments.UNIV)
# 주요 계정을 가리키는 XBRL 요소 이름(끝이 이것과 같으면 그 계정으로 본다 — 접두어는 해마다 다르다)
CONCEPTS = X.CONCEPTS
# 못 찾았을 때 '이 이름이 그 계정일 수 있다'고 후보로 볼 이름 조각(소문자). 진단용 — 판정에는 쓰지 않는다
STEMS = {"revenue": ("revenue", "sales"), "op_income": ("operating",), "net_income": ("profitloss", "netincome", "netprofit"),
         "equity": ("equity", "capital"), "assets": ("assets",)}
GATE_OK, GATE_GAP = 0.80, 0.10                    # 주요 계정 5개가 다 있는 비율 하한 · 사라진 회사와 살아남은 회사의 차이 상한(판정 #170)
NAME_MIN, NAME_TOP = 3, 6                         # 후보 이름은 회사 3곳 이상에서 나온 것만, 계정마다 6개까지(한 회사만 쓰는 이름은 적지 않는다)
MISSING = ("013", "014")                          # 자료·파일 없음 → '받지 못함'으로 센다
FATAL = ("010", "011", "012", "020", "021", "800", "901")   # 키·접근·호출 한도·점검 → 더 물어도 소용없다. 멈추고 판정하지 않는다
GATE = ("상장 중", "후보 크기")
STATUS = re.compile(rb"<status>\s*(\d+)\s*</status>")
DIGITS = re.compile(r"\d{4,}")


def kind_of(name: str) -> str | None:
    return next((k for k in KINDS if k in name), None)


def fy_ends(rows: list[dict]) -> dict[str, str]:
    """회사별 결산월: 그해 낸 사업보고서(정정 포함)의 기간 달. 사업보고서가 없던 회사는 빠진다(12월로 본다)."""
    out = {}
    for r in rows:
        m = R.PERIOD.search(r["name"])
        if m and "사업보고서" in r["name"]:
            out[r["corp"]] = m.group(2)
    return out


def reprt_code(name: str, fy: str = "12") -> str | None:
    """보고서 이름 '사업보고서 (2012.12)' → 보고서 코드. 분기보고서는 결산월(fy)에서 몇 달 지났는지로 1분기·3분기를 가린다
    (3월 결산 회사의 '분기보고서 (2012.06)'은 1분기다)."""
    m, kind = R.PERIOD.search(name), kind_of(name)
    if not m or not kind:
        return None
    if kind == "사업보고서":
        return "11011"
    if kind == "반기보고서":
        return "11012"
    try:
        k = (int(m.group(2)) - int(fy)) % 12
    except ValueError:
        k = -1
    return {3: "11013", 9: "11014"}.get(k) or REPRT.get(m.group(2)) or "11013"


def xbrl_zip(fetch: Fetch, key: str, rcept_no: str, code: str) -> tuple[bytes | None, str]:
    """XBRL 원본 파일(ZIP). 없으면 (None, 상태 코드)."""
    b = get_bytes(fetch, f"{BASE}/fnlttXbrl.xml", {"crtfc_key": key, "rcept_no": rcept_no, "reprt_code": code}, source="opendart/xbrl")
    if b[:2] == b"PK":
        return b, "000"
    m = STATUS.search(b[:400])
    return None, m.group(1).decode() if m else "모름"


def xbrl_any(fetch: Fetch, key: str, rcept_no: str, code: str, sleep=time.sleep) -> tuple[bytes | None, str, int, bool]:
    """정한 코드로 묻고, '없음'이면 다른 코드로도 물어 본다. (ZIP, 처음 상태, 다시 물은 횟수, 다른 코드로 받았나).
    다시 묻다가 키·한도 같은 오류가 오면 그 상태를 돌려준다(부르는 쪽이 멈춘다)."""
    b, st = xbrl_zip(fetch, key, rcept_no, code)
    if b is not None or st not in MISSING:
        return b, st, 0, False
    tries = 0
    for alt in CODES:
        if alt == code:
            continue
        sleep(0.15)
        tries += 1
        b2, st2 = xbrl_zip(fetch, key, rcept_no, alt)
        if b2 is not None:
            return b2, st, tries, True
        if st2 in FATAL:
            return None, st2, tries, False
    return None, st, tries, False


def instance_tags(zip_bytes: bytes) -> tuple[int, list[str]]:
    """ZIP 안 인스턴스 문서(.xbrl) **전부**의 요소 이름(접두어 뗀 것). (읽은 문서 수, 이름들). 못 읽으면 (0, [])."""
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return 0, []
    files, tags = 0, []
    for n in z.namelist():
        if not n.lower().endswith(".xbrl"):
            continue
        try:
            root = ET.fromstring(z.read(n))
        except (ET.ParseError, zipfile.BadZipFile, KeyError):
            continue
        files += 1
        tags += [el.tag.rsplit("}", 1)[-1] for el in root.iter() if isinstance(el.tag, str)]
    return files, tags


def concepts_of(tags: list[str]) -> dict:
    """요소 이름들에서 주요 계정이 몇 번씩 나오나. 값은 읽지 않는다(있고 없음만)."""
    return {k: sum(1 for t in tags if t in ends or any(t.endswith("_" + e) for e in ends)) for k, ends in CONCEPTS.items()}


def concepts_in(zip_bytes: bytes) -> dict:
    files, tags = instance_tags(zip_bytes)
    if not files:
        return {"instance": False}
    return {"instance": True, "files": files, "contexts": sum(1 for t in tags if t == "context"), **concepts_of(tags)}


def candidates(tags: list[str], missing: list[str]) -> dict[str, set]:
    """못 찾은 계정마다, 이름 조각이 맞는 요소 이름(긴 숫자는 #으로 가린다 — 회사 고유번호가 요소 이름에 들어가는 일이 있다)."""
    names = {DIGITS.sub("#", t) for t in tags}
    return {k: {n for n in names if any(s in n.lower() for s in STEMS[k])} for k in missing}


def by_hash(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: hashlib.sha256(r["rcept"].encode()).hexdigest())


def sample(rows: list[dict], n: int) -> list[dict]:
    """성적과 무관하게 고른 표본: 접수번호 해시 순서(다시 돌려도 같은 표본). 정정 보고서와 보고서 종류를 모르는 줄은 뺀다."""
    return by_hash([r for r in rows if not r["revised"] and reprt_code(r["name"]) and r["rcept"]])[:n]


def stratum(r: dict, listed: dict | None, alive: set | None) -> tuple[str, str, str]:
    """(상장 여부, 크기, 생존). 상장 중 = 접수한 달에 시세 줄이 있던 회사, 크기 = 그달 후보 문턱을 넘었나, 사라짐 = 지금은 시세가 없는 회사."""
    d = str(r.get("rcept_dt") or r.get("rcept") or "")
    month = None if listed is None else listed.get(f"{d[:4]}-{d[4:6]}")
    if month is None:
        on, size = "상장 여부 모름", "-"
    elif r["corp"] in month:
        big = month[r["corp"]]
        on, size = "상장 중", "후보 크기" if big is True else "작음" if big is False else "크기 모름"
    else:
        on, size = "상장 아님", "-"
    return on, size, "생존 모름" if alive is None else "살아남음" if r["corp"] in alive else "사라짐"


def label(g: tuple) -> str:
    return "·".join(x for x in g if x != "-")


def _share(recs: list[dict], key: str) -> float | None:
    return sum(1 for x in recs if x[key]) / len(recs) if recs else None


def view(recs: list[dict], pops: dict[tuple, int], keep) -> dict:
    """keep(층)으로 고른 층들을 모집단 크기로 가중한, 살아남은 쪽·사라진 쪽의 받은 비율과 그 차이. 표준오차는 층별 표본 분산으로(층화 표본)."""
    out, var = {}, {}
    lives = sorted({g[2] for g in pops if keep(g)})
    for life in lives:
        gs = [g for g in pops if keep(g) and g[2] == life]
        parts = [(pops[g], xs) for g in gs for xs in [[x for x in recs if x["g"] == g]] if xs and pops[g]]
        tot = sum(p for p, _ in parts)
        out[life] = {"모집단": sum(pops[g] for g in gs), "표본": sum(len(xs) for _, xs in parts),
                     "받은 비율": sum(p * _share(xs, "ok") for p, xs in parts) / tot if tot else None,
                     "주요 계정 5개": sum(p * _share(xs, "full") for p, xs in parts) / tot if tot else None}
        var[life] = sum((p / tot) ** 2 * _share(xs, "ok") * (1 - _share(xs, "ok")) / len(xs) for p, xs in parts) if tot else None
    a, g = out.get("살아남음", {}).get("받은 비율"), out.get("사라짐", {}).get("받은 비율")
    both = a is not None and g is not None
    out["차이"] = (a - g) if both else None
    out["차이 표준오차"] = math.sqrt(var["살아남음"] + var["사라짐"]) if both else None
    sides = [out[life] for life in lives if out[life]["받은 비율"] is not None]
    tot = sum(s["모집단"] for s in sides)
    out["받은 비율(모집단 가중)"] = sum(s["모집단"] * s["받은 비율"] for s in sides) / tot if tot else None
    out["주요 계정 5개(모집단 가중)"] = sum(s["모집단"] * s["주요 계정 5개"] for s in sides) / tot if tot else None
    out["pass"] = bool(out["주요 계정 5개(모집단 가중)"] is not None and out["주요 계정 5개(모집단 가중)"] >= GATE_OK
                       and (out["차이"] is None or abs(out["차이"]) <= GATE_GAP))
    return out


def probe(fetch: Fetch, key: str, year: int, n: int, alive_corps: set | None, log=print, sleep=time.sleep, corps: set | None = None,
          listed: dict | None = None, sectors: dict | None = None, cover: dict | None = None, api: dict | None = None,
          stock_of: dict | None = None) -> dict:
    """year년에 접수된 정기보고서를 (상장 여부 × 크기 × 지금 살아 있나)로 나눠 층마다 표본을 뽑고 XBRL 원본 경로를 잰다.
    alive_corps: 지금도 시세가 있는 회사의 고유번호. corps: 종목코드가 있었던 회사의 고유번호(법인 구분 없이 받은 뒤 이 회사들만 남긴다).
    listed: {'2012-03': {고유번호: 후보 크기였나}} — 그달 시세가 있던 회사만(`listed_by_month`). sectors: 고유번호 → 업종 코드(KSIC).
    cover: 그해 시세가 있던 종목 가운데 고유번호를 아는 비율(`listed_by_month`가 준다) — 표본에 아예 들어오지 못한 회사가 얼마나 되는지 함께 적는다.
    n: 상장 중인 층마다 뽑을 건수(그 밖의 층은 n/4 — 관문에는 쓰지 않고 어떤 보고서였는지만 본다).
    api·stock_of: (2015년부터) API에서 받은 값(`xbrl.api_index`)과 고유번호 → 종목코드 — 주면 XBRL에서 꺼낸 값을 API 값과 맞춰 본다(파서 검증)."""
    rows = R.filings(fetch, key, year, year, log=lambda s: None, sleep=sleep, keep=corps)
    fy = fy_ends(rows)
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if not r["revised"] and r["rcept"] and reprt_code(r["name"]):
            groups.setdefault(stratum(r, listed, alive_corps), []).append(r)
    basis = "상장 중" if any(g[0] == "상장 중" for g in groups) else "상장 여부 모름"
    if any(g[:2] == GATE for g in groups):
        gate_name, gate = "상장 중·후보 크기(시가총액 1000억·하루 평균 거래대금 5억 이상)", (lambda g: g[:2] == GATE)
    else:
        gate_name, gate = f"{basis} 전부(크기를 가리지 못함)", (lambda g: g[0] == basis)
    fin = lambda corp: None if not sectors or corp not in sectors else str(sectors[corp])[:2] in FIN  # noqa: E731
    recs, status, asked, rescued, n_files, stop = [], Counter(), 0, 0, Counter(), None
    cand, seen = {k: Counter() for k in CONCEPTS}, set()                  # 후보 이름은 보고서가 아니라 **회사 수**로 센다(한 회사의 이름이 여러 번 세어지지 않게)
    for g in sorted(groups):
        if stop:
            break
        for r in by_hash(groups[g])[: n if g[0] == basis else max(10, n // 4)]:
            f = fy.get(r["corp"], "12")
            try:
                b, st, tries, alt = xbrl_any(fetch, key, r["rcept"], reprt_code(r["name"], f), sleep=sleep)
            except HttpError:
                b, st, tries, alt = None, "연결 실패", 0, False
            status[st] += 1
            if st in FATAL:
                stop = st
                break
            asked += bool(tries)
            rescued += alt
            sleep(0.15)
            if b is None and st not in MISSING:                          # 오류 응답은 '없음'으로 세지 않는다(표본에서 뺀다)
                continue
            files, tags = instance_tags(b) if b else (0, [])
            c = concepts_of(tags) if files else {}
            if files:
                n_files[min(files, 3)] += 1
                for k, names in candidates(tags, [k for k in CONCEPTS if not c[k]]).items():
                    fresh = {nm for nm in names if (r["corp"], k, nm) not in seen}
                    seen.update((r["corp"], k, nm) for nm in fresh)
                    cand[k].update(fresh)
            elif b is not None:
                status["ZIP에 인스턴스 없음"] += 1
            recs.append({"g": g, "ok": bool(files), "full": bool(files and all(c[k] > 0 for k in CONCEPTS)), "fin": fin(r["corp"]),
                         "dec": f == "12", "kind": kind_of(r["name"]), **{k: bool(c.get(k)) for k in CONCEPTS},
                         "vx": extract(b, r, api, stock_of) if files else None})
    pops = lambda keep_row: {g: sum(1 for r in rs if keep_row(r)) for g, rs in groups.items()}  # noqa: E731
    allpop = pops(lambda r: True)
    in_gate = [x for x in recs if gate(x["g"])]
    got = [x for x in in_gate if x["ok"]]
    part = lambda xs: {"표본": len(xs), "받은 비율": _share(xs, "ok")}  # noqa: E731
    out = {"연도": year, "정기보고서(접수 기준)": len(rows), "그중 원본": sum(1 for r in rows if not r["revised"]),
           "시세 종목 → 고유번호 연결": cover or {},
           "모집단": {label(g): len(rs) for g, rs in sorted(groups.items())},
           "표본": {label(g): {"건수": len(xs), "받은 비율": _share(xs, "ok"), "주요 계정 5개": _share(xs, "full")}
                  for g in sorted(groups) for xs in [[x for x in recs if x["g"] == g]]},
           "관문 정의": gate_name,
           "관문": view(recs, allpop, gate),
           "관문·금융업 제외(참고)": view([x for x in recs if x["fin"] is False], pops(lambda r: fin(r["corp"]) is False), gate),
           "상장 중 전체(참고)": view(recs, allpop, lambda g: g[0] == basis),
           "1차처럼 전부(참고)": view(recs, allpop, lambda g: True),
           "관문 표본 나눠 보기": {"금융업": part([x for x in in_gate if x["fin"]]), "업종 모름": part([x for x in in_gate if x["fin"] is None]),
                            "12월 결산 아님": part([x for x in in_gate if not x["dec"]]),
                            "보고서 종류": {k: part(xs) for k in KINDS for xs in [[x for x in in_gate if x["kind"] == k]] if xs}},
           "다른 보고서 코드로 다시 물은 건수": asked, "그렇게 받은 건수": rescued, "응답 상태": dict(status), "멈춤": stop,
           "인스턴스 문서 수(3은 3개 이상)": dict(sorted(n_files.items())),
           "계정별 있는 비율(관문 표본 중 받은 것)": {k: _share(got, k) for k in CONCEPTS} if got else {},
           "못 찾은 계정의 후보 이름(회사 수)": {k: dict(sorted(((nm, v) for nm, v in c.items() if v >= NAME_MIN), key=lambda kv: (-kv[1], kv[0]))[:NAME_TOP])
                                      for k, c in cand.items()},
           "값 꺼내기(관문 표본 중 받은 것)": values_report(got, api is not None)}
    out["pass"] = bool(out["관문"]["pass"] and not stop)
    log(f"{year}년 재무 자료 관문(XBRL 원본 경로): {out}")
    pct = lambda v: "—" if v is None else f"{v * 100:.1f}%"  # noqa: E731
    gap = lambda v: f"{pct(v['차이'])}p(표준오차 {pct(v['차이 표준오차'])}p)"  # noqa: E731
    s = out["관문"]
    log(f"{year}년 요약 — 관문[{gate_name}]: 받은 비율 {pct(s['받은 비율(모집단 가중)'])} · 살아남음 {pct(s.get('살아남음', {}).get('받은 비율'))}"
        f"({s.get('살아남음', {}).get('표본', 0)}건) · 사라짐 {pct(s.get('사라짐', {}).get('받은 비율'))}({s.get('사라짐', {}).get('표본', 0)}건)"
        f" · 차이 {gap(s)} · 주요 계정 5개 {pct(s['주요 계정 5개(모집단 가중)'])} → {'통과' if out['pass'] else '미달'}"
        f"{' (멈춤: ' + str(stop) + ')' if stop else ''} | 참고 차이: 상장 중 전체 {gap(out['상장 중 전체(참고)'])} · 1차처럼 전부 {gap(out['1차처럼 전부(참고)'])}"
        f" · 금융업 제외 {gap(out['관문·금융업 제외(참고)'])}")
    vr = out["값 꺼내기(관문 표본 중 받은 것)"]
    if vr:
        match = vr.get("API와 맞춰 보기") or {}
        log(f"{year}년 값 꺼내기 — 다섯 다 {pct(vr['다섯 다 꺼낸 비율'])} · 고른 변형 {vr['고른 변형']}"
            + (" | API와 같음(같은 접수): " + " · ".join(f"{k} {pct(m['같음 비율(같은 접수)'])}({m['같은 접수']}건)" for k, m in match.items()) if match else ""))
    return out


def extract(b: bytes, r: dict, api: dict | None, stock_of: dict | None) -> dict:
    """받은 XBRL 하나에서 다섯 계정 값을 꺼내고(변형은 `xbrl.choose`), API 값이 있으면 맞춰 본다. 값 자체는 남기지 않는다(맞았나만)."""
    _, cands = X.candidates(b, r["name"])
    var, vals = X.choose(cands)
    end = X.period_end(r["name"])
    d8 = str(r.get("rcept_dt") or "")
    filed = f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}"
    out = {"_var": var}
    for k in CONCEPTS:
        sp = X.target_span(r["name"], k)
        mine = vals.get((k, sp))
        amb = any(d["value"] is None for (kk, s_, _v), d in cands.items() if kk == k and s_ == sp)
        cmp_ = None
        ref = (api or {}).get(((stock_of or {}).get(r["corp"]), k, end, sp)) if api is not None else None
        if ref:
            same = filed in ref
            av = ref[filed] if same else ref[max(ref)]
            if mine is None:
                cmp_ = ("못 꺼냄", same, None)
            elif X.close(mine, av):
                cmp_ = ("같음", same, None)
            else:
                alt = next((v for v in X.VARIANTS if v != var and (cands.get((k, sp, v)) or {}).get("value") is not None
                            and X.close(cands[(k, sp, v)]["value"], av)), None)
                cmp_ = ("다름", same, alt)
        hint = None
        if cmp_ and cmp_[1] and cmp_[0] != "같음" and not cmp_[2]:        # 같은 접수인데 못 꺼냈거나 다르고, 다른 변형도 안 맞으면: API 값을 가진 이름을 찾아 본다
            hint = sorted(X.names_with(b, r["name"], sp, av))
        out[k] = {"got": mine is not None, "amb": amb, "how": (cands.get((k, sp, var)) or {}).get("how"),
                  "rank": (cands.get((k, sp, var)) or {}).get("rank"), "cmp": cmp_, "hint": hint, "corp": r["corp"]}
    return out


def values_report(got: list[dict], with_api: bool) -> dict:
    """받은 보고서들의 값 꺼내기 성적: 고른 변형, 계정별로 꺼낸 비율·모호·확장 요소로 꺼낸 비율, (API가 있으면) 맞춘 결과."""
    xs = [x["vx"] for x in got if x.get("vx")]
    if not xs:
        return {}
    out = {"보고서": len(xs), "고른 변형": dict(Counter(v["_var"] or "없음" for v in xs)),
           "계정별 꺼낸 비율": {k: sum(v[k]["got"] for v in xs) / len(xs) for k in CONCEPTS},
           "다섯 다 꺼낸 비율": sum(all(v[k]["got"] for k in CONCEPTS) for v in xs) / len(xs),
           "모호(같은 자리에 다른 값)": {k: sum(v[k]["amb"] for v in xs) for k in CONCEPTS},
           "확장 요소로 꺼낸 것": {k: sum(v[k]["how"] == "suffix" for v in xs) for k in CONCEPTS},
           "옛 이름(뒤 순위)으로 꺼낸 것": {k: sum((v[k]["how"] == "exact" and (v[k]["rank"] or 0) > 0) for v in xs) for k in CONCEPTS}}
    if with_api:
        m = {}
        for k in CONCEPTS:
            cs = [v[k]["cmp"] for v in xs if v[k]["cmp"]]
            same = [c for c in cs if c[1]]
            m[k] = {"API 있음": len(cs), "같은 접수": len(same), "같음(같은 접수)": sum(c[0] == "같음" for c in same),
                    "다름(같은 접수)": sum(c[0] == "다름" for c in same), "못 꺼냄(같은 접수)": sum(c[0] == "못 꺼냄" for c in same),
                    "다른 변형이면 같음": dict(Counter(c[2] for c in same if c[0] == "다름" and c[2])),
                    "API가 다른 접수(정정본)": len(cs) - len(same), "그중 같음": sum(c[0] == "같음" for c in cs if not c[1])}
            m[k]["같음 비율(같은 접수)"] = m[k]["같음(같은 접수)"] / len(same) if same else None
            names = Counter()
            for corp, hint in {(v[k]["corp"], tuple(v[k]["hint"])) for v in xs if v[k].get("hint")}:   # 회사마다 한 번
                names.update(hint)
            m[k]["API 값을 가진 이름(회사 수)"] = dict(sorted(((nm, c) for nm, c in names.items() if c >= NAME_MIN), key=lambda kv: (-kv[1], kv[0]))[:NAME_TOP])
        out["API와 맞춰 보기"] = m
    return out


def alive_codes(store) -> set | None:
    """가장 최근 달 시세에 줄이 있는 종목코드. 시세가 없으면 None."""
    man = store.get_json("kr/px/manifest.json", {}) or {}
    months = sorted(k for k in man if len(k) == 7)
    df = store.get_frame(f"kr/px/{months[-1]}.parquet") if months else None
    if df is None or not len(df):
        return None
    return set(df["code"].astype(str))


def alive_corps(store, codes: dict[str, str]) -> set | None:
    """가장 최근 달 시세에 줄이 있는 종목의 고유번호. codes: 종목코드 → 고유번호."""
    alive = alive_codes(store)
    return None if alive is None else {codes[c] for c in alive if c in codes}


def big_codes(df, size: dict = SIZE) -> dict[str, bool]:
    """종목코드 → 그달 후보 크기였나(그달 마지막 시가총액 ≥ 문턱이고 하루 평균 거래대금 ≥ 문턱). 실험은 20일 평균 거래대금을 쓰지만
    여기서는 달 평균으로 근사한다. 열이 없으면 빈 사전(크기를 모른다)."""
    if "mcap" not in df.columns or "value" not in df.columns:
        return {}
    d = df.sort_values("date") if "date" in df.columns else df
    g = d.groupby("code")
    ok = (g["mcap"].last() >= size["min_mcap"]) & (g["value"].mean() >= size["min_value"])
    return {str(c): bool(v) for c, v in ok.items()}


def listed_by_month(store, year: int, codes: dict[str, str], alive: set | None = None, size: dict = SIZE) -> tuple[dict | None, dict]:
    """year년 달마다 {고유번호: 후보 크기였나(모르면 None)} — 그달 시세 줄이 있던 회사만(시세 파일이 하나도 없으면 None: 상장 여부를 가리지 못한다).
    그리고 그해 시세가 있던 종목 가운데 고유번호를 아는 비율. 고유번호를 모르는 종목의 회사는 공시 목록에서 걸러져 표본에 들어오지 못하므로
    (특히 사라진 종목 쪽) 그 크기를 숨기지 않고 적는다. 끝자리가 0인 코드만 보통주로 보고 센다(우선주는 회사 고유번호가 따로 없다)."""
    out, seen = {}, set()
    for m in range(1, 13):
        ym = f"{year}-{m:02d}"
        df = store.get_frame(f"kr/px/{ym}.parquet")
        if df is None or not len(df):
            continue
        df = df.assign(code=df["code"].astype(str))
        cs = set(df["code"])
        seen |= cs
        big = big_codes(df, size)
        out[ym] = {codes[c]: big.get(c) for c in cs if c in codes}
    common = {c for c in seen if c.endswith("0")}
    share = lambda cs: (sum(1 for c in cs if c in codes) / len(cs)) if cs else None  # noqa: E731
    cover = {"시세가 있던 종목(끝자리 0)": len(common), "그중 고유번호를 아는 비율": share(common)}
    if alive is not None:
        gone = common - alive
        cover.update({"지금도 있는 종목": len(common & alive), "지금도 있는 종목 중 아는 비율": share(common & alive),
                      "사라진 종목": len(gone), "사라진 종목 중 아는 비율": share(gone)})
    return (out or None), cover


def sectors(store) -> dict[str, str]:
    """회사 고유번호 → 업종 코드(KSIC). 회사 개황 표(`kr/corp.parquet`와 조각들)에서 읽는다. 없는 회사는 빠진다."""
    out = {}
    for name in ["kr/corp.parquet"] + [f"kr/corp/{i}.parquet" for i in range(8)]:
        df = store.get_frame(name)
        if df is None or not len(df) or "induty_code" not in df or "corp_code" not in df:
            continue
        for corp, ind in zip(df["corp_code"].astype(str), df["induty_code"]):
            if isinstance(ind, str) and ind.strip():
                out[corp] = ind.strip()
    return out
