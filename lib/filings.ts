import 'server-only';
import { shared } from './edgeCache';
import {
  FILINGS_COVERED_SQL, FILINGS_DAYS, FILINGS_LIMIT, RECENT_FILINGS_SQL, decideFilings, filingsSource, sinceIso, toFilings,
  type Filing, type FilingRow,
} from './filingsView';

export type { Filing } from './filingsView';

/** 종목의 최근 공시(최근 FILINGS_DAYS일·FILINGS_LIMIT건). 수집 기록이 없거나 DB를 못 읽으면 null — 화면은 '연결 중'. */
export function getFilings(market: 'KR' | 'US', code: string): Promise<Filing[] | null> {
  return shared(`filings:${market}:${code}`, 300_000, () => readFilings(market, code), (v) => v !== null);
}

async function readFilings(market: string, code: string): Promise<Filing[] | null> {
  const source = filingsSource(market);
  if (!source || typeof code !== 'string' || !code) return null;
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const sql = neon(url);
    const since = sinceIso(new Date(), FILINGS_DAYS);
    const cov = (await sql.query(FILINGS_COVERED_SQL, [source, since])) as { covered: boolean }[];
    const rows = (await sql.query(RECENT_FILINGS_SQL, [market, code, since, FILINGS_LIMIT])) as FilingRow[];
    return decideFilings(cov[0]?.covered === true, toFilings(market, rows));
  } catch (e) {
    console.error('getFilings: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}
