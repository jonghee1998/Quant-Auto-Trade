// 종목 설명(AI가 쓴 "왜 올랐나" 글): 종목마다 한 줄(stock_notes). 날짜 줄(daily_brief)과 상관없이 쓴 날짜와 함께 계속 보인다.
// 목록(트렌드·관심 종목)은 한 줄 글(line)만 전부, 종목 화면은 그 종목 글 하나만 읽는다. 읽지 못하면 null — 화면은 '글 없음'으로 그린다.
import 'server-only';
import { shared } from './edgeCache';
import type { AiWhy, StockNote } from './types';

const UTC_Z = `'YYYY-MM-DD"T"HH24:MI:SS"Z"'`;
/** 목록용: 모든 종목의 한 줄 글과 조사한 때. 목록에 든 때(since)는 글이 없는 줄에만 싣는다(읽는 양을 줄인다). 때는 UTC 글자(Z)로 받는다 */
export const NOTE_LINES_SQL = `select key, note ->> 'line' as line, to_char(asked_at at time zone 'UTC', ${UTC_Z}) as "askedAt", case when coalesce(note ->> 'line', '') = '' then to_char(since at time zone 'UTC', ${UTC_Z}) end as since from stock_notes`;
/** 종목 화면용: 그 종목 글 하나와 때들 */
export const NOTE_ONE_SQL = `select to_char(asked_at at time zone 'UTC', ${UTC_Z}) as "askedAt", to_char(since at time zone 'UTC', ${UTC_Z}) as since, note from stock_notes where key = $1`;

/** 목록용 한 줄: line은 글(없으면 null), askedAt은 조사한 때, since는 목록에 든 때(글이 없는 줄만) */
export type NoteRow = { line: string | null; askedAt: string | null; since: string | null };

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

/** 'YYYY-MM-DDTHH:MM:SSZ' → 한국 날짜 'YYYY-MM-DD'. 못 읽으면 null. */
export function koreanDay(iso: unknown): string | null {
  if (typeof iso !== 'string') return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? new Date(t + 9 * 3_600_000).toISOString().slice(0, 10) : null;
}

/** 제목 줄 끝에 붙는 글: '12월 27일 작성'(한국 날짜). 날짜를 모르면 빈 글. */
export function writtenLabel(askedAt: unknown): string {
  const day = koreanDay(askedAt);
  return day ? `${Number(day.slice(5, 7))}월 ${Number(day.slice(8, 10))}일 작성` : '';
}

/** 표의 글 하나를 화면이 쓰는 모양으로 검사. 모양이 다르면 null(화면이 멈추지 않게). */
export function toNote(askedAt: unknown, note: unknown): StockNote | null {
  if (!isObj(note) || typeof note.line !== 'string' || typeof note.text !== 'string') return null;
  const why = note as unknown as AiWhy;
  return {
    ...why,
    tags: Array.isArray(note.tags) ? note.tags.filter((t): t is string => typeof t === 'string') : [],
    evidence: Array.isArray(note.evidence) ? (note.evidence.filter(isObj) as AiWhy['evidence']) : [],
    confidence: note.confidence === '높음' || note.confidence === '보통' || note.confidence === '낮음' ? note.confidence : '낮음',
    askedAt: typeof askedAt === 'string' ? askedAt : '',
  };
}

/** 모든 종목의 한 줄 글 {키: 글}. 표가 없거나 DB를 못 읽으면 null. */
export async function getNoteLines(): Promise<Record<string, string> | null> {
  const rows = await getNoteRows();
  return rows === null ? null : linesOf(rows);
}

/** 모든 종목의 줄 {키: 줄}(글 없는 줄 포함). DB를 못 읽으면 null. */
export function getNoteRows(): Promise<Record<string, NoteRow> | null> {
  return shared('notes:rows', 60_000, readRows, (v) => v !== null);
}

/** 줄 목록 → 글이 있는 줄만 {키: 한 줄 글} */
export function linesOf(rows: Record<string, NoteRow> | null): Record<string, string> {
  return Object.fromEntries(Object.entries(rows ?? {}).filter(([, r]) => r.line).map(([k, r]) => [k, r.line as string]));
}

/** 종목 하나의 글. note가 null이면 '이 종목은 글이 없음'(askedAt·since는 있으면 채워 글 없는 사정을 구분), 전체가 null이면 '읽지 못함'. */
export function getNote(key: string): Promise<{ note: StockNote | null; askedAt: string | null; since: string | null; row: boolean } | null> {
  return shared(`notes:${key}`, 60_000, () => readOne(key), (v) => v !== null);
}

const utc = (v: unknown) => (typeof v === 'string' && v !== '' ? v : null);

async function readRows(): Promise<Record<string, NoteRow> | null> {
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const rows = (await neon(url).query(NOTE_LINES_SQL, [])) as { key: string; line: unknown; askedAt: unknown; since: unknown }[];
    return Object.fromEntries(rows.filter((r) => typeof r.key === 'string').map((r) => [r.key, { line: typeof r.line === 'string' && r.line !== '' ? r.line : null, askedAt: utc(r.askedAt), since: utc(r.since) }]));
  } catch (e) {
    console.error('getNoteRows: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}

async function readOne(key: string): Promise<{ note: StockNote | null; askedAt: string | null; since: string | null; row: boolean } | null> {
  const url = process.env.DATABASE_URL;
  if (!url || typeof key !== 'string' || !key) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const rows = (await neon(url).query(NOTE_ONE_SQL, [key])) as { askedAt: unknown; since: unknown; note: unknown }[];
    const r = rows[0];
    return { note: r ? toNote(r.askedAt, r.note) : null, askedAt: r ? utc(r.askedAt) : null, since: r ? utc(r.since) : null, row: !!r };
  } catch (e) {
    console.error('getNote: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}
