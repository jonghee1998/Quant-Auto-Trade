// 투자·실험실 화면의 트랙별 시도·유망을 DB 실험 기록(experiments의 탐색·검증 줄)과 AI 판정(lab_verdicts)에서 계산하는 순수 함수와 상수 SQL.
// DB·환경변수·지금 시각을 읽지 않고 예외를 내지 않는다 — node 테스트가 바로 import한다. 읽기는 lib/labRecord.ts.
// 줄 모양은 quant/lab/track/run.py가 쓰는 그대로이고, 확정 규칙은 docs/LAB.md 규칙 8 (23), 검증 결과는 (25)의 ①만 쓴다.
import { TRACK_IDS, TRACK_TEST_NAMES, type TrackExp, type TrackId } from './labTracks.ts';

/** 테스트 하나가 다 모였을 때의 탐색 조합 수(룰 M·Q, 나머지 M·Q × all·y10·y5). tests/test_track_screen_parity.py가 REGISTRY와 비교한다. */
export const EXPECTED_COMBOS: Record<TrackId, number> = { rule: 2, ml: 6, dl: 6, etc: 6 };

/** 이름마다 마지막 줄만. 전송량을 아끼려고 쓰는 칸만 고른다. 잠금 줄(…_LOCK)은 검증 결과가 아니라 뺀다.
 *  추세선 돌파의 oos_mix 줄은 '무효 표시가 붙은 첫 실행 줄'과 '다시 잰 _OOS2_ 줄'만 읽고(통합 바구니의 oos_mix 줄은 안 읽음),
 *  그 평균은 화면으로 옮기지 않는다(null). void = 무효 표시 여부(quant/lab/track/borun.py SQL_VOID가 붙이는 metrics의 void 키). */
export const TRACK_RECORD_SQL = `select distinct on (strategy) strategy, period,
  params->>'id' as test_id, params->>'rebal' as rebal, params->>'train' as train, params->>'neighbor' as neighbor,
  case when jsonb_typeof(params->'knobs') = 'object'
    then (select count(*) from jsonb_object_keys(params->'knobs'))::int end as knobs,
  case when period = 'oos_mix' then null else metrics->'mean' end as mean,
  coalesce(metrics->'error' = 'null'::jsonb, false) as clean,
  (period = 'oos_mix' and metrics ? 'void') as void
  from experiments
  where not final
  and (period in ('disc', 'oos_us', 'oos_kr') or (period = 'oos_mix' and (metrics ? 'void' or strategy like '%!_OOS2!_%' escape '!')))
  and strategy like 'TK!_%' escape '!' and strategy not like '%!_LOCK' escape '!'
  order by strategy, id desc`;

/** 테스트마다 마지막 판정(근거 Issue 번호가 가장 큰 것). '판정 불가'는 앞 판정을 바꾸지 않는다. 쓰는 곳은 scripts/lab_verdicts.py. */
export const TRACK_VERDICT_SQL = `select distinct on (test_id) test_id, verdict from lab_verdicts where verdict <> '판정 불가' order by test_id, issue desc`;

const isNum = (x: unknown): x is number => typeof x === 'number' && Number.isFinite(x);
const isPos = (x: unknown): boolean => isNum(x) && x > 0;

/** 유망 = 평균 > 0, 이웃의 2/3 이상이 > 0, 이웃 중앙값 > 0. quant/lab/track/verdict.py is_promising과 같은 규칙(tests/fixtures/track_promising.json). */
export function isPromising(mean: unknown, neighborMeans: unknown): boolean {
  if (!isPos(mean) || !Array.isArray(neighborMeans) || neighborMeans.length === 0) return false;
  const n = neighborMeans.length;
  if (3 * neighborMeans.filter(isPos).length < 2 * n) return false;
  const sorted = neighborMeans.map((v: unknown) => (isNum(v) ? v : -Infinity)).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  const mid = Math.floor(n / 2);
  return (n % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2) > 0;
}

const ID_RE = /^TK_(RULE|ML|DL|ETC)_([0-9]+)$/;
const OOS_RE = /^_OOS_(US_BOWL|US_ETF|KR)_([^_]+)_([^_]+)$/;

type Run = { mean: number | null; clean: boolean };
type Combo = { base?: Run & { knobs: number | null }; around: Map<string, Run> };
type Test = { id: string; track: TrackId; num: number; combos: Map<string, Combo>; oos: Map<string, Run & { combo: string }>; voided: boolean; redone: boolean };

const isText = (x: unknown): x is string => typeof x === 'string' && x !== '';

const newTest = (id: string, m: RegExpExecArray): Test =>
  ({ id, track: m[1].toLowerCase() as TrackId, num: Number(m[2]), combos: new Map(), oos: new Map(), voided: false, redone: false });

function group(rows: unknown): Test[] {
  const tests = new Map<string, Test>();
  if (!Array.isArray(rows)) return [];
  for (const row of rows as unknown[]) {
    if (typeof row !== 'object' || row === null) continue;
    const r = row as Record<string, unknown>;
    const id = r.test_id;
    const m = typeof id === 'string' ? ID_RE.exec(id) : null;
    if (!m || typeof id !== 'string' || !isText(r.strategy)) continue;
    if (r.period === 'oos_mix') {
      // 평균은 읽지 않는다. void가 참거짓이 아니면 어느 쪽인지 모르는 줄이라 건너뛴다. 통합 바구니 줄(무효 표시도 _OOS2_ 이름도 없음)은 버린다.
      if (typeof r.void !== 'boolean') continue;
      // 이름이 '<id>_OOS_<판>'(첫 확인, 무효 표시 있음) 또는 '<id>_OOS2_<판>'(다시 잰 줄, 표시 없음)인 줄만 쓴다.
      const redo = !r.void && r.strategy.startsWith(`${id}_OOS2_`);
      if (!redo && !(r.void && r.strategy.startsWith(`${id}_OOS_`))) continue;
      let t = tests.get(id);
      if (!t) { t = newTest(id, m); tests.set(id, t); }
      if (r.void) t.voided = true; else t.redone = true;
      continue;
    }
    // 평균 자리에 수가 아닌 것이 있으면 틀린 줄이다(null = 구간 0개·계산 오류). 건너뛴 만큼 조합이 모자라 그 테스트는 확정되지 않는다.
    if (r.mean !== null && r.mean !== undefined && typeof r.mean !== 'number') continue;
    const run: Run = { mean: isNum(r.mean) ? r.mean : null, clean: r.clean === true };
    let t = tests.get(id);
    if (!t) {
      t = newTest(id, m);
      tests.set(id, t);
    }
    if (r.period === 'oos_us' || r.period === 'oos_kr') {
      const o = r.strategy.startsWith(id) ? OOS_RE.exec(r.strategy.slice(id.length)) : null;
      if (o) t.oos.set(r.strategy, { ...run, combo: `${o[2]}_${o[3]}` });
      continue;
    }
    if (r.period !== 'disc' || !isText(r.rebal) || !isText(r.train)) continue;
    const key = `${r.rebal}_${r.train}`;
    const isBase = r.neighbor === null || r.neighbor === undefined;
    if (r.strategy !== (isBase ? `${id}_${key}` : `${id}_${key}_${String(r.neighbor)}`)) continue;
    let c = t.combos.get(key);
    if (!c) {
      c = { around: new Map() };
      t.combos.set(key, c);
    }
    if (isBase) c.base = { ...run, knobs: Number.isInteger(r.knobs) ? (r.knobs as number) : null };
    else c.around.set(r.strategy, run);
  }
  return [...tests.values()];
}

/** 확정: 조합이 다 모였고, 조합마다 이웃이 2×조절값 개수이고, 기본·이웃 줄 어디에도 계산 오류가 없다(run.py _disc의 complete). */
function isComplete(t: Test): boolean {
  if (t.combos.size !== EXPECTED_COMBOS[t.track]) return false;
  return [...t.combos.values()].every(({ base, around }) =>
    base !== undefined && base.clean && base.knobs !== null && around.size === 2 * base.knobs && [...around.values()].every((n) => n.clean));
}

/** 마지막 판정이 '탈락'인 테스트 id. 형식이 틀린 줄은 건너뛴다. */
function fallenIds(verdicts: unknown): Set<unknown> {
  if (!Array.isArray(verdicts)) return new Set();
  return new Set((verdicts as unknown[])
    .filter((v): v is Record<string, unknown> => typeof v === 'object' && v !== null && (v as Record<string, unknown>).verdict === '탈락')
    .map((v) => v.test_id));
}

function judge(t: Test, fallen: boolean): Pick<TrackExp, 'status' | 'note'> {
  const good = [...t.combos].filter(([, c]) => isPromising(c.base?.mean, [...c.around.values()].map((n) => n.mean))).map(([key]) => key);
  const head = `탐색 조합 ${t.combos.size}개 중 ${good.length}개 유망`;
  if (fallen) return { status: '탈락', note: `${head} · 판정 탈락` };
  if (good.length === 0) return { status: '탈락', note: head };
  if (t.oos.size === 0) return { status: '유망', note: `${head} · 검증 전` };
  // 오류 없이 잰 평균이 0 이하면 그 조합은 이미 진 것이 확실하다. '통과'는 여기서 붙이지 않는다(사람이 확인해 TRACK_EXPS에 적음).
  const lost = new Set([...t.oos.values()].filter((o) => o.clean && o.mean !== null && o.mean <= 0).map((o) => o.combo));
  return good.every((key) => lost.has(key))
    ? { status: '탈락', note: `${head} · 검증에서 통과 없음` }
    : { status: '유망', note: `${head} · 검증 기록 있음, 통과 확인 전` };
}

/** DB 줄 → 테스트(id) 하나가 시도 하나. 확정되지 않은 테스트(오류 있음·덜 모임)는 넣지 않는다. 트랙 순서, 그 안에서 번호 순.
 *  verdicts는 TRACK_VERDICT_SQL의 줄: '탈락'만 결과를 바꾸고, 후보·보류는 그대로 둔다(통과는 사람만 적음). */
export function recordExps(rows: unknown, verdicts: unknown = []): TrackExp[] {
  const fallen = fallenIds(verdicts);
  const last = lastVerdicts(verdicts);
  return group(rows)
    .filter((t) => t.voided || isComplete(t))
    .sort((a, b) => TRACK_IDS.indexOf(a.track) - TRACK_IDS.indexOf(b.track) || a.num - b.num || (a.id < b.id ? -1 : 1))
    .map((t) => ({ id: t.id, track: t.track, name: TRACK_TEST_NAMES[t.id] ?? t.id.slice('TK_'.length), ...(t.voided ? judgeVoid(t, last.get(t.id)) : judge(t, fallen.has(t.id))) }));
}

const VOID_NOTE = '계산 오류로 무효(미래 정보)';

/** 테스트마다 목록의 마지막 판정(글자만). 틀린 줄은 건너뛴다. */
function lastVerdicts(verdicts: unknown): Map<unknown, string> {
  const out = new Map<unknown, string>();
  if (!Array.isArray(verdicts)) return out;
  for (const v of verdicts as unknown[]) {
    if (typeof v !== 'object' || v === null) continue;
    const { test_id, verdict } = v as Record<string, unknown>;
    if (typeof test_id === 'string' && isText(verdict) && verdict !== '판정 불가') out.set(test_id, verdict);
  }
  return out;
}

/** 무효 줄이 있는 테스트: 유망·통과에 세지 않는다. 판정은 다시 잰 _OOS2_ 줄이 있을 때만 읽는다(재기 전 판정을 새 판정처럼 보이지 않게). */
function judgeVoid(t: Test, verdict: string | undefined): Pick<TrackExp, 'status' | 'note'> {
  if (!t.redone) return { status: '무효', note: VOID_NOTE };
  if (verdict === undefined) return { status: '무효', note: `첫 확인은 ${VOID_NOTE} · 다시 잰 기록 있음, 판정 전` };
  return { status: verdict === '탈락' ? '탈락' : '무효', note: `첫 확인은 ${VOID_NOTE} · 다시 잰 판정 ${verdict}` };
}
