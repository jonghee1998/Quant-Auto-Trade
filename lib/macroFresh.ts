// 지표(macro_series) 계열별 최신 기준일·평소 간격·멈춤 판정(순수 계산). 오늘 날짜는 인자로 받는다 — 테스트에서 바로 불러온다.
// 화면용 '들어왔나' 점검이지 신호 계산이 아니다: 기준일(ref_date)만 보고 값·발표일은 읽지 않는다.
// SQL 문장은 여기 한 곳에만 두고 lib/status.ts가 그대로 실행한다(tests/db/70_macro_fresh.test.sql의 복사본과 문장 전체 비교).

/** 평소 간격을 재는 창(오늘 − 400일 ~ 오늘) */
export const FRESH_WINDOW_DAYS = 400;
/** 멈춤 한도의 최소 일수 */
export const FRESH_MIN_LIMIT_DAYS = 14;
/** 멈춤 한도 = 평소 간격 × 이 배수(최소 FRESH_MIN_LIMIT_DAYS) */
export const FRESH_GAP_MULT = 3;

/**
 * 계열마다 한 행: series, source(가장 늦은 기준일 행의 source), last_ref, points(창 안 서로 다른 기준일 수),
 * gap(창 안 이웃 기준일 차이의 중앙값, 점 2개 미만이면 null). $1 = KST 오늘 'YYYY-MM-DD'. 오늘 뒤 기준일은 모두 뺀다.
 */
export const MACRO_FRESH_SQL =
  'with d as (select distinct series, ref_date from macro_series where ref_date <= $1::date), ' +
  's as (select distinct on (series) series, source from macro_series where ref_date <= $1::date ' +
  'order by series, ref_date desc, source), ' +
  `w as (select series, ref_date - lag(ref_date) over (partition by series order by ref_date) as diff from d where ref_date >= $1::date - ${FRESH_WINDOW_DAYS}), ` +
  `l as (select series, max(ref_date)::text as last_ref, (count(*) filter (where ref_date >= $1::date - ${FRESH_WINDOW_DAYS}))::int as points from d group by series), ` +
  'g as (select series, percentile_cont(0.5) within group (order by diff::float8) as gap from w where diff is not null group by series) ' +
  'select l.series, s.source, l.last_ref, l.points, g.gap from l join s on s.series = l.series left join g on g.series = l.series order by l.series';

/** DB 행(숫자는 드라이버에 따라 string으로 올 수 있다) */
export type MacroFreshRow = {
  series: string; source: string; last_ref: string; points: string | number; gap: string | number | null;
};
export type MacroFresh = {
  series: string; source: string; lastRef: string; ageDays: number;
  gapDays: number | null; limitDays: number | null; cadence: string; stale: boolean;
};

/** 테스트 비교용: $1을 날짜 리터럴로 바꾸고 공백을 한 칸으로 줄인다(실행에는 쓰지 않는다) */
export function macroSqlWithToday(q: string, today: string): string {
  return q.replace(/\$1/g, () => `'${today}'`).replace(/\s+/g, ' ').trim();
}

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

/** 'YYYY-MM-DD' → UTC 자정 기준 일 번호(시간대 영향 없음) */
function dayNumber(day: string): number {
  const [y, m, d] = day.split('-').map(Number);
  return Math.round(Date.UTC(y, m - 1, d) / 86400e3);
}

export function cadenceLabel(gap: number | null): string {
  if (gap === null || !Number.isFinite(gap)) return '주기 모름';
  if (gap <= 3) return '매일';
  if (gap <= 10) return '매주';
  if (gap <= 45) return '매달';
  return `약 ${Math.round(gap)}일마다`;
}

/** 한 계열 판정: 나이 = 오늘 − 마지막 기준일, 한도 = max(14, 3 × round(평소 간격)), 간격을 모르면 멈춤 */
export function judgeFresh(row: MacroFreshRow, today: string): MacroFresh {
  const ageDays = dayNumber(today) - dayNumber(row.last_ref);
  const g = row.gap === null || row.gap === undefined ? null : Number(row.gap);
  const gapDays = g !== null && Number.isFinite(g) ? g : null;
  const limitDays = gapDays === null ? null : Math.max(FRESH_MIN_LIMIT_DAYS, FRESH_GAP_MULT * Math.round(gapDays));
  return {
    series: row.series, source: row.source, lastRef: row.last_ref, ageDays, gapDays, limitDays,
    cadence: cadenceLabel(gapDays), stale: limitDays === null ? true : ageDays > limitDays,
  };
}

/** 행 목록 → 판정 목록(멈춤 먼저, 그 안에서 series 오름차순). last_ref가 'YYYY-MM-DD'가 아닌 행은 버린다. */
export function buildMacroFresh(rows: MacroFreshRow[], today: string): MacroFresh[] {
  return rows
    .filter((r) => r && typeof r.last_ref === 'string' && DAY_RE.test(r.last_ref) && Number.isFinite(dayNumber(r.last_ref)))
    .map((r) => judgeFresh(r, today))
    .sort((a, b) => (a.stale === b.stale ? (a.series < b.series ? -1 : a.series > b.series ? 1 : 0) : a.stale ? -1 : 1));
}
