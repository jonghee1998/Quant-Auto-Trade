// 표별 저장 공간(Neon 무료 512MB) 합계·경고·큰 표 목록(순수 계산). 기준은 quant/ingest/storage_check.py와 같다.
// 카탈로그(pg_class)의 표 이름·크기·추정 행 수만 보고 어떤 표의 값 열도 읽지 않는다.
// SQL 문장은 여기 한 곳에만 두고 lib/status.ts가 그대로 실행한다(tests/db/80_table_sizes.test.sql의 복사본과 문장 전체 비교).

/** Neon 무료 저장 공간(바이트) — storage_check.py LIMIT_BYTES와 같은 값 */
export const FREE_DB_BYTES = 512 * 1024 * 1024;
/** 이 비율 이상이면 경고 — storage_check.py WARN_RATIO와 같은 값 */
export const STORAGE_WARN_RATIO = 0.8;
/** 화면에 보여 줄 큰 표 수 — storage_check.py LIST_LIMIT와 같은 값 */
export const TABLE_LIST_LIMIT = 5;

/**
 * public 표·구체화 뷰마다 한 행: name, bytes(색인·TOAST 포함), est_rows(pg_class.reltuples, 모르면 -1). 크기 내림차순·이름 오름차순.
 * lib/status.ts의 dbBytes 합계 조회와 같은 관계 기준이다(분할 표 부모 'p'는 크기 0이라 넣지 않는다).
 */
export const TABLE_SIZES_SQL = `
select c.relname::text as name,
       pg_total_relation_size(c.oid)::bigint as bytes,
       c.reltuples::float8 as est_rows
  from pg_class c
  join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = 'public'
   and c.relkind in ('r', 'm')
 order by bytes desc, name asc
`;

/** DB 행(숫자는 드라이버에 따라 string으로 올 수 있다) */
export type TableSizeRow = { name: string; bytes: string | number | null; est_rows: string | number | null };
export type TableSize = { name: string; bytes: number; rows: number | null };
export type TableSizes = { totalBytes: number; share: number; warn: boolean; over: boolean; top: TableSize[] };

/** 숫자 또는 숫자 문자열만 받는다(null·빈 문자열·글자는 NaN) */
function num(v: unknown): number {
  if (typeof v === 'number') return v;
  if (typeof v === 'string' && v.trim() !== '') return Number(v);
  return NaN;
}

/** 행 목록 → 합계·비율·경고(합계 >= 80%)·넘음(합계 > 100%)·큰 표 최대 5개. 크기가 숫자가 아니거나 음수인 행은 버린다. */
export function buildTableSizes(rows: TableSizeRow[]): TableSizes {
  const all: TableSize[] = [];
  for (const r of rows) {
    if (!r || typeof r.name !== 'string') continue;
    const bytes = num(r.bytes);
    if (!Number.isFinite(bytes) || bytes < 0) continue;
    const est = num(r.est_rows);
    all.push({ name: r.name, bytes, rows: Number.isFinite(est) && est >= 0 ? Math.round(est) : null });
  }
  all.sort((a, b) => b.bytes - a.bytes || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  const totalBytes = all.reduce((s, t) => s + t.bytes, 0);
  return {
    totalBytes,
    share: totalBytes / FREE_DB_BYTES,
    warn: totalBytes >= FREE_DB_BYTES * STORAGE_WARN_RATIO,
    over: totalBytes > FREE_DB_BYTES,
    top: all.slice(0, TABLE_LIST_LIMIT),
  };
}
