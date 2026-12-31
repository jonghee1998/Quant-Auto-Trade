import 'server-only';
import { memo } from './memo';
import {
  REQUIRED_SOURCES_SQL, STREAK_DAYS_SQL, buildSources, dayOk, judgePhase1, kstToday, statusCacheKey, streakWindow, stoppedSources,
  type Day, type Phase1, type RunRow, type SourceStatus,
} from './streak';
import { MACRO_FRESH_SQL, buildMacroFresh, type MacroFresh, type MacroFreshRow } from './macroFresh';
import { TABLE_SIZES_SQL, buildTableSizes, type TableSizeRow, type TableSizes } from './storage';

export type { SourceStatus } from './streak';
export type DataStatus = {
  sources: SourceStatus[]; dbBytes: number | null; briefDate: string | null; briefGap: unknown; aiAt: string | null; phase1: Phase1 | null; macro: MacroFresh[] | null;
  tables: TableSizes | null; stopped: string[] | null;
};

const NAMES: Record<string, string> = {
  tiingo: '미국 시세 (Tiingo)', fred: '미국 경제 지표 (FRED)', 'data.go.kr': '한국 시세·지수 (data.go.kr)',
  google_news: '뉴스 (구글 뉴스)', finnhub: '미국 뉴스 (Finnhub)', sec: '미국 재무 (SEC)', naver: '한국 뉴스 (네이버)',
  ecb: '원/달러 (유럽중앙은행)', westmetall: '구리 (Westmetall)', opendart: '한국 재무 (OpenDART)', ecos: '한국 경제 지표 (한국은행 ECOS)',
  opendart_filings: '한국 공시 목록 (OpenDART)', sec_filings: '미국 공시 목록 (SEC)',
};
export const sourceName = (s: string) => NAMES[s] ?? s;

/** 수집 기록(ingest_runs) 최근 7일: 소스별 날마다 성공했나, 마지막 실행의 건수·실패·점검(partial).오류 문구는 수집 때 이미 비밀값을 가렸다. */
// 오늘(KST)은 캐시를 보기 전에 한 번만 정한다: 키가 날짜별이라 자정을 넘기면 전날 기준 값이 남지 않는다.
export function getStatus(): Promise<DataStatus | null> {
  const today = kstToday(Date.now());
  return memo(statusCacheKey(today), 60_000, () => readStatus(today), (v) => v !== null);
}

/** today(KST 'YYYY-MM-DD')만 기준으로 읽는다(현재 시각을 다시 보지 않는다). */
async function readStatus(today: string): Promise<DataStatus | null> {
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const sql = neon(url);
    // 날짜·소스별로 DB에서 묶어 온다(수천 건을 화면 쪽에서 돌리면 Workers CPU 한도에 걸릴 수 있다)
    const runs = (await sql`
      with r as (
        select source, dataset, (started_at at time zone 'Asia/Seoul')::date as day, status, coalesce(rows, 0) as n, error, started_at
        from ingest_runs where started_at >= now() - interval '7 days'),
      -- 같은 날 같은 데이터를 여러 번 돌렸으면 마지막 결과만 본다(고치기 전 실패가 남아 '일부 실패'로 보이지 않게)
      l as (select distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc)
      select source, day::text as day, bool_and(status <> 'failed') as ok, count(*)::int as jobs,
             (count(*) filter (where status = 'failed'))::int as failed, sum(n)::bigint as n,
             to_char(max(started_at) at time zone 'Asia/Seoul', 'MM/DD HH24:MI') as at,
             (array_agg(dataset || ': ' || error order by started_at desc) filter (where status = 'failed'))[1] as err,
             (count(*) filter (where status = 'partial'))::int as warned,
             (array_agg(dataset || ': ' || error order by started_at desc) filter (where status = 'partial'))[1] as warn
      from l group by source, day order by source, day desc`) as RunRow[];
    // 각 값은 따로 읽는다: 하나가 느리거나 실패해도 수집 기록은 보이게
    const one = async <T,>(q: Promise<unknown>, pick: (r: Record<string, unknown>) => T): Promise<T | null> => {
      try { const r = (await q) as Record<string, unknown>[]; return r[0] ? pick(r[0]) : null; } catch (e) { console.error('getStatus: 보조 값 실패', e instanceof Error ? e.name : 'unknown'); return null; }
    };
    // pg_database_size는 Neon에서 느릴 수 있어 표 크기 합으로 대신(색인 포함)
    const dbBytes = await one(sql`select coalesce(sum(pg_total_relation_size(c.oid)), 0)::bigint as b from pg_class c
      join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relkind in ('r', 'm')`, (r) => Number(r.b));
    const brief = await one(sql`select date::text as d, payload->'gap' as gap, payload->'ai'->>'generatedAt' as ai from daily_brief order by date desc limit 1`,
      (r) => ({ d: (r.d as string) ?? null, gap: r.gap ?? null, ai: (r.ai as string) ?? null }));
    // 연속 일수(30일 창)·1단계 판정: 문장은 lib/streak.ts 상수를 그대로 실행한다. 묶기는 DB에서(원본 행을 가져오지 않는다).
    const { since } = streakWindow(today);
    let streakDays: Map<string, Day[]> | null = null;
    try {
      const rows = (await sql.query(STREAK_DAYS_SQL, [since, today])) as { source: string; day: string; statuses: string[] }[];
      streakDays = new Map();
      for (const r of rows) {
        const d = { day: r.day, ok: dayOk(r.statuses) };
        const l = streakDays.get(r.source); if (l) l.push(d); else streakDays.set(r.source, [d]);
      }
    } catch (e) { console.error('getStatus: 연속 조회 실패', e instanceof Error ? e.name : 'unknown'); streakDays = null; }
    let required: string[] | null = null;
    try {
      const rows = (await sql.query(REQUIRED_SOURCES_SQL, [])) as { source: string }[];
      required = rows.map((r) => r.source);
    } catch (e) { console.error('getStatus: 필수 소스 조회 실패', e instanceof Error ? e.name : 'unknown'); required = null; }
    // 지표 최신 기준일(멈춤 점검): 문장은 lib/macroFresh.ts 상수를 그대로 실행한다. 값 열은 읽지 않는다.
    let macro: MacroFresh[] | null = null;
    try {
      const rows = (await sql.query(MACRO_FRESH_SQL, [today])) as MacroFreshRow[];
      macro = buildMacroFresh(rows, today);
    } catch (e) { console.error('getStatus: 지표 날짜 조회 실패', e instanceof Error ? e.name : 'unknown'); macro = null; }
    // 표별 저장 공간: 문장은 lib/storage.ts 상수를 그대로 실행한다(카탈로그만, 값 열은 읽지 않는다).
    let tables: TableSizes | null = null;
    try {
      const rows = (await sql.query(TABLE_SIZES_SQL, [])) as TableSizeRow[];
      tables = buildTableSizes(rows);
    } catch (e) { console.error('getStatus: 표 크기 조회 실패', e instanceof Error ? e.name : 'unknown'); tables = null; }
    const sources = buildSources(runs, streakDays, today);
    const phase1 = streakDays && required ? judgePhase1(required, streakDays, today) : null;
    const stopped = stoppedSources(required, sources.map((x) => x.source));
    return { sources, dbBytes, briefDate: brief?.d ?? null, briefGap: brief?.gap ?? null, aiAt: brief?.ai ?? null, phase1, macro, tables, stopped };
  } catch (e) {
    console.error('getStatus: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}
