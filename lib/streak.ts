// 수집 연속 일수·1단계 판정(순수 계산). 시각·오늘 날짜는 모두 인자로 받는다 — 테스트에서 바로 불러온다.
// SQL 문장은 여기 한 곳에만 두고 lib/status.ts가 그대로 실행한다(tests/db/50_streak_days.test.sql의 복사본과 문장 전체 비교).

/** 1단계 완료 조건 '2주 연속' */
export const STREAK_GOAL = 14;
/** 연속을 세는 창(오늘 포함 일수) */
export const STREAK_WINDOW = 30;

export type Day = { day: string; ok: boolean | null };
export type SourceStatus = {
  source: string; lastAt: string; lastStatus: string; lastRows: number; jobsLast: number; failedLast: number;
  days: Day[]; lastError: string | null;
  /** 마지막 날 점검(partial)으로 끝난 데이터 수와 가장 최근 점검 문구(160자까지) */
  warnedLast: number; lastWarning: string | null;
  streak: number | null; streakCapped: boolean;
};
export type Phase1 = { done: boolean; required: number; behind: string[] };
/** lib/status.ts 7일 조회의 결과 행(날짜 내림차순). warned·warn = 그날 dataset별 최신 실행 중 partial 수·가장 최근 partial 문구 */
export type RunRow = {
  source: string; day: string; ok: boolean; jobs: number; failed: number; n: string | number; at: string; err: string | null;
  warned: number; warn: string | null;
};

/** 그 시각의 KST 날짜 'YYYY-MM-DD' */
export const kstToday = (nowMs: number): string => new Date(nowMs + 9 * 3600e3).toISOString().slice(0, 10);

/** 날짜별 캐시 키 — KST 자정을 넘기면 새 키라 새 날짜로 다시 계산한다 */
export const statusCacheKey = (today: string): string => 'status:' + today;

/** (source, KST 날짜)별로 dataset마다 마지막 '완료' 기록(running 제외)의 status 목록. $1=since, $2=today */
export const STREAK_DAYS_SQL =
  "with r as (select source, dataset, (started_at at time zone 'Asia/Seoul')::date as day, status, started_at from ingest_runs " +
  "where status <> 'running' and (started_at at time zone 'Asia/Seoul')::date between $1::date and $2::date), " +
  'l as (select distinct on (source, day, dataset) * from r order by source, day, dataset, started_at desc) ' +
  'select source, day::text as day, array_agg(status) as statuses from l group by source, day';

/** 완료 기록이 한 번이라도 있는 소스(전체 기간) */
export const REQUIRED_SOURCES_SQL = "select distinct source from ingest_runs where status <> 'running'";

/** 테스트 비교용: $1·$2를 날짜 리터럴로 바꾸고 공백을 한 칸으로 줄인다(실행에는 쓰지 않는다) */
export function sqlWithDates(q: string, since: string, today: string): string {
  return q.replace(/\$1/g, () => `'${since}'`).replace(/\$2/g, () => `'${today}'`).replace(/\s+/g, ' ').trim();
}

/** 'YYYY-MM-DD'에 n일 더한다(UTC 계산이라 시간대 영향 없음) */
export function addDays(day: string, n: number): string {
  const [y, m, d] = day.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

export function streakWindow(today: string): { since: string; today: string } {
  return { since: addDays(today, -(STREAK_WINDOW - 1)), today };
}

/** 한 소스·하루의 dataset별 마지막 완료 상태 → 모두 성공 true, 하나라도 실패 false, 완료 없음 null */
export function dayOk(statuses: string[]): boolean | null {
  const done = statuses.filter((s) => s !== 'running');
  if (done.length === 0) return null;
  if (done.some((s) => s === 'failed')) return false;
  return done.every((s) => s === 'success' || s === 'partial') ? true : false;
}

/** 오늘부터 거꾸로 true가 이어지는 날 수. 오늘이 null/없음이면 어제부터, 오늘이 false면 0. capped = since까지 끊김 없음 */
export function collectStreak(days: Day[], today: string, since: string): { n: number; capped: boolean } {
  const map = new Map<string, boolean | null>();
  for (const d of days) {
    if (d.day > today || d.day < since) continue;
    const prev = map.get(d.day);
    // 같은 날이 두 번 오면 실패가 우선, 그다음 성공
    if (prev === false) continue;
    if (prev === true && d.ok === null) continue;
    map.set(d.day, d.ok);
  }
  const t = map.get(today);
  if (t === false) return { n: 0, capped: false };
  let cur = t === true ? today : addDays(today, -1);
  let n = 0;
  let last: string | null = null;
  while (cur >= since && map.get(cur) === true) {
    n++; last = cur; cur = addDays(cur, -1);
  }
  return { n, capped: n > 0 && last === since };
}

export function streakLabel(n: number | null, capped: boolean): string {
  if (n === null) return '연속 확인 못 함';
  return `연속 ${n}일` + (capped ? ' 이상' : '') + (n >= STREAK_GOAL ? '(2주 달성)' : '');
}

/** 7일 조회 행(runs)으로 소스 목록을 만들고, streakDays로 연속 일수를 채운다. 목록은 runs에 있는 소스만. */
export function buildSources(runs: RunRow[], streakDays: Map<string, Day[]> | null, today: string): SourceStatus[] {
  const days: string[] = [];
  for (let i = 6; i >= 0; i--) days.push(addDays(today, -i));
  const { since } = streakWindow(today);
  const by = new Map<string, RunRow[]>();
  for (const r of runs) { const l = by.get(r.source); if (l) l.push(r); else by.set(r.source, [r]); }
  return [...by.entries()].map(([source, rs]) => {
    const last = rs[0]; // 날짜 내림차순
    const st = streakDays ? collectStreak(streakDays.get(source) ?? [], today, since) : null;
    return {
      source, lastAt: last.at, lastStatus: last.failed === 0 ? 'ok' : last.failed === last.jobs ? 'failed' : 'partial',
      lastRows: Number(last.n), jobsLast: last.jobs, failedLast: last.failed,
      days: days.map((day) => { const x = rs.find((r) => r.day === day); return { day, ok: x ? x.ok : null }; }),
      lastError: last.err?.slice(0, 160) ?? null,
      // 이 필드가 없는 옛 행(undefined)은 0·null
      warnedLast: Number(last.warned ?? 0), lastWarning: last.warn?.slice(0, 160) ?? null,
      streak: st ? st.n : null, streakCapped: st ? st.capped : false,
    };
  });
}

/** 1단계 판정: 완료 기록이 한 번이라도 있는 소스가 모두 STREAK_GOAL일 이상 연속이면 달성(소스 0개면 미달) */
export function judgePhase1(required: string[], streakDays: Map<string, Day[]>, today: string): Phase1 {
  const { since } = streakWindow(today);
  const names = [...new Set(required)].sort();
  const behind = names.filter((s) => collectStreak(streakDays.get(s) ?? [], today, since).n < STREAK_GOAL);
  return { done: names.length > 0 && behind.length === 0, required: names.length, behind };
}

/** 완료 기록이 있는데 최근 7일 목록에 없는 소스(이름 오름차순·중복 없음). required가 null(조회 실패)이면 null */
export function stoppedSources(required: string[] | null, seen: string[]): string[] | null {
  if (required === null) return null;
  const have = new Set(seen);
  return [...new Set(required)].filter((s) => !have.has(s)).sort();
}
