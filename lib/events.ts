import 'server-only';
import { shared } from './edgeCache';
import { isEventGroup, type EventRow } from './eventMarks';

export type EventData = { rows: EventRow[]; older: string[] };

/** 지표 묶음(us·kr·fx·copper…)이나 즐겨찾기 종목('US:AAPL')의 주요 사건 설명(market_events). 표가 없거나 DB를 못 읽으면 빈 값 — 화면은 점만(설명 대기)으로 보인다. */
export function getEvents(grp: string, since: string): Promise<EventData> {
  return shared(`events:${grp}:${since}`, 300_000, () => readEvents(grp, since), (v) => v.rows.length > 0);
}

async function readEvents(grp: string, since: string): Promise<EventData> {
  const url = process.env.DATABASE_URL;
  const empty: EventData = { rows: [], older: [] };
  if (!url || !isEventGroup(grp) || !/^\d{4}-\d{2}-\d{2}$/.test(since)) return empty;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const sql = neon(url);
    const rows = (await sql`select date::text as date, status, title, what, why, sources, win_from::text as "winFrom", win_to::text as "winTo", tries
                            from market_events where grp = ${grp} and date >= ${since}::date - 7 order by date desc`) as EventRow[];
    const old = (await sql`select date::text as date from market_events where grp = ${grp} and date < ${since}::date - 7`) as { date: string }[];
    return { rows: rows.map((r) => ({ ...r, sources: Array.isArray(r.sources) ? r.sources : [] })), older: old.map((r) => r.date) };
  } catch (e) {
    console.error('getEvents: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return empty;
  }
}
