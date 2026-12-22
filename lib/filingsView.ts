// 종목 상세 '최근 공시'용 순수 함수와 상수 SQL(DB·환경변수를 읽지 않는다 — node 테스트가 바로 import).
// filings.filed_at은 수집 때 접수일 현지 23:59:59로 적혀 있다(한국 Asia/Seoul, 미국 America/New_York).
// 그래서 화면 날짜는 UTC 날짜가 아니라 그 시장 시간대 날짜이고, filed_at <= now()로 거르지 않는다(오늘 접수분이 밤까지 숨음).

export type FilingMarket = 'KR' | 'US';
export type Filing = { id: string; day: string; kind: string; label: string; title: string; url: string | null };
export type FilingRow = { receipt_no: string; market: string; code: string | null; kind: string | null; title: string | null; filed_at: string };

export const FILINGS_DAYS = 90;
export const FILINGS_LIMIT = 10;

/** $1 market, $2 code, $3 창 시작(ISO), $4 건수. filed_at은 세션 시간대와 무관한 한 형식(UTC 'Z')으로만 낸다. */
export const RECENT_FILINGS_SQL = `select receipt_no, market, code, kind, title,
  to_char(filed_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') as filed_at
  from filings
  where market = $1 and code = $2 and filed_at >= $3::timestamptz
  order by filed_at desc, receipt_no desc
  limit $4`;

/** $1 수집 source, $2 창 시작(ISO). 그 시장 공시 수집이 창 안에 끝난(success·partial) 기록이 있나. */
export const FILINGS_COVERED_SQL = `select exists(select 1 from ingest_runs
  where source = $1 and dataset = 'filings' and status in ('success', 'partial')
  and finished_at >= $2::timestamptz) as covered`;

const ZONES: Record<FilingMarket, string> = { KR: 'Asia/Seoul', US: 'America/New_York' };
const SOURCES: Record<FilingMarket, string> = { KR: 'opendart_filings', US: 'sec_filings' };
const isMarket = (m: string): m is FilingMarket => m === 'KR' || m === 'US';

/** 그 시장 공시 수집의 ingest_runs source. 모르는 시장은 null. */
export function filingsSource(market: string): string | null {
  return isMarket(market) ? SOURCES[market] : null;
}

const dayFormats = new Map<string, Intl.DateTimeFormat>();

/** filed_at(ISO)을 그 시장 시간대의 접수일 'YYYY-MM-DD'로. 잘못된 값·모르는 시장은 null. */
export function filedDay(market: string, filedAtIso: string): string | null {
  if (!isMarket(market) || typeof filedAtIso !== 'string' || !filedAtIso) return null;
  const t = Date.parse(filedAtIso);
  if (!Number.isFinite(t)) return null;
  const zone = ZONES[market];
  let f = dayFormats.get(zone);
  if (!f) {
    f = new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' });
    dayFormats.set(zone, f);
  }
  const parts = Object.fromEntries(f.formatToParts(new Date(t)).map((p) => [p.type, p.value]));
  const day = `${parts.year}-${parts.month}-${parts.day}`;
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null;
}

const US_NAMES: Record<string, string> = {
  '10-K': '연간 보고', '10-Q': '분기 보고', '8-K': '수시 보고', '6-K': '해외 기업 수시 보고', '20-F': '해외 기업 연간 보고',
};

/** 공시 종류의 화면 이름. 한국은 그대로(빈 값이면 '공시'), 미국은 서식 이름을 풀고 '/A'는 ' 정정'. 모르는 서식은 그대로. */
export function kindLabel(market: string, kind: string | null | undefined): string {
  const k = (kind ?? '').trim();
  if (market !== 'US') return k || '공시';
  if (!k) return '공시';
  const amended = k.endsWith('/A');
  const base = amended ? k.slice(0, -2) : k;
  const name = US_NAMES[base];
  if (!name) return k;
  return amended ? `${name} 정정` : name;
}

/** 원문 링크. 고정 호스트(DART·SEC)와 형식 검사를 통과한 값만 넣는다 — 그 밖은 null. */
export function filingLink(market: string, receiptNo: string | null | undefined, code: string | null | undefined, kind: string | null | undefined): string | null {
  if (market === 'KR') {
    return typeof receiptNo === 'string' && /^\d{14}$/.test(receiptNo)
      ? `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receiptNo}` : null;
  }
  if (market === 'US') {
    if (typeof code !== 'string' || !/^[A-Z0-9.\-]{1,10}$/.test(code)) return null;
    return `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${encodeURIComponent(code)}&type=${encodeURIComponent(kind ?? '')}&dateb=&owner=include&count=40`;
  }
  return null;
}

const TITLE_MAX = 120;

/** DB 줄을 화면 항목으로. 제목 없음·날짜 잘못·다른 시장 줄은 버리고 최대 FILINGS_LIMIT개. */
export function toFilings(market: string, rows: readonly FilingRow[]): Filing[] {
  const out: Filing[] = [];
  for (const r of rows) {
    if (out.length >= FILINGS_LIMIT) break;
    if (!r || r.market !== market) continue;
    const title = typeof r.title === 'string' ? r.title.replace(/\s+/g, ' ').trim() : '';
    if (!title) continue;
    const day = filedDay(market, r.filed_at);
    if (!day) continue;
    const kind = (r.kind ?? '').trim();
    out.push({
      id: String(r.receipt_no), day, kind, label: kindLabel(market, kind),
      title: title.length > TITLE_MAX ? title.slice(0, TITLE_MAX) : title,
      url: filingLink(market, r.receipt_no, r.code, kind),
    });
  }
  return out;
}

/** 수집 기록이 없으면 null(연결 중 — '공시가 없어요'라고 말할 수 없음), 있으면 항목 그대로(빈 배열 가능). */
export function decideFilings(covered: boolean, items: Filing[]): Filing[] | null {
  return covered === true ? items : null;
}

/** now − days일의 ISO 문자열(창 시작). */
export function sinceIso(now: Date, days: number): string {
  return new Date(now.getTime() - days * 86_400_000).toISOString();
}
