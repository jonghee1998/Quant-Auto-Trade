// 글이 없는 종목에 '왜 없는지'와 '언제 쓰는지'를 정한다. 서버·테스트 공용(의존성 없음), 지금 시각은 인자로 받는다.
// 회차(round·next)는 요약 payload의 notes(quant/snapshot.py note_round)를 그대로 읽어 비교만 한다. 토요일을 따로 계산하지 않는다.
import { gapToday } from './briefAge.ts';

/** 글이 없는 종목 한 줄의 저장값(UTC 'YYYY-MM-DDTHH:MM:SSZ' 글자). 줄이 없으면 null. */
export type NoteMark = { askedAt: string | null; since: string | null } | null | undefined;
/** 요약 payload의 notes: 이번·다음 회차 시작('2026-12-26T12:00+09:00' 꼴) */
export type NoteRound = { round: string; next: string } | null | undefined;

/** none = 조사했지만 이유 없음, before = 작성 전, late = 밀림 */
export type NoteGap = {
  kind: 'none' | 'before' | 'late';
  /** none: 조사한 한국 날짜 */
  asked: string | null;
  /** 쓸 날(한국 날짜). 모르면 null */
  day: string | null;
  /** none에서 next의 날이 이미 지남 */
  passed: boolean;
};

/** 시간대가 붙은 글자만 읽는다(없으면 null). */
const readMs = (v: unknown): number | null => {
  if (typeof v !== 'string' || !/(Z|[+-]\d{2}:?\d{2})$/.test(v)) return null;
  const t = Date.parse(v);
  return Number.isFinite(t) ? t : null;
};
/** 한국 날짜 'YYYY-MM-DD' */
const kday = (t: number | null): string | null => (t === null || Math.abs(t) > 8.6e15 ? null : new Date(t + 9 * 3_600_000).toISOString().slice(0, 10));

const BEFORE_UNKNOWN: NoteGap = { kind: 'before', asked: null, day: null, passed: false };

/** 글이 없는 종목 하나의 사정. 예외를 던지지 않는다. */
export function noteGap(mark: NoteMark, notes: NoteRound, nowMs: number): NoteGap {
  try {
    const round = readMs(notes?.round);
    const next = readMs(notes?.next);
    if (!mark || round === null || next === null) return BEFORE_UNKNOWN;
    const today = gapToday(nowMs);
    const asked = readMs(mark.askedAt);
    if (asked !== null && asked >= round) {
      const day = kday(next);
      return { kind: 'none', asked: kday(asked), day, passed: !!(day && today && day < today) };
    }
    const since = readMs(mark.since);
    if (since === null) return BEFORE_UNKNOWN;
    const day = kday(since >= round ? next : round);
    return { kind: day && today && day < today ? 'late' : 'before', asked: null, day, passed: false };
  } catch {
    return BEFORE_UNKNOWN;
  }
}

/** 'YYYY-MM-DD' → 'M월 D일' */
const md = (day: string) => `${Number(day.slice(5, 7))}월 ${Number(day.slice(8, 10))}일`;

/** 종목 화면 카드: 오른쪽 작은 표시와 아래 한 줄 */
export function gapCard(g: NoteGap): { tag: string; line: string } {
  if (g.kind === 'none') {
    const head = `${g.asked ? `${md(g.asked)} 조사. ` : ''}뚜렷한 이유 없음.`;
    return { tag: '이유 없음', line: g.passed ? `${head} 다음 수집 뒤 다시 작성` : g.day ? `${head} 다음 작성 ${md(g.day)}` : head };
  }
  if (g.kind === 'late') return { tag: '밀림', line: `${g.day ? `${md(g.day)}에 ` : ''}못 씀. 다음 수집 뒤 다시 작성` };
  return { tag: '작성 전', line: g.day ? `${md(g.day)} 작성 예정` : '주 1회 작성' };
}

/** 트렌드 목록의 종목 줄(글이 나오던 자리) */
export function gapListLine(g: NoteGap): string {
  if (g.kind === 'none') return 'AI 해석: 조사했지만 뚜렷한 이유 없음';
  if (g.kind === 'late') return 'AI 해석 밀림. 다음 수집 뒤 다시 작성';
  return g.day ? `AI 해석 아직 없음. ${md(g.day)} 작성 예정` : 'AI 해석 아직 없음';
}

/** 종목 고른 기준 아래 한 줄: 고른 탭 종목들의 가장 늦은 조사 날짜. 없으면 날짜 없이. */
export function weeklyLine(askedAts: (string | null | undefined)[]): string {
  let best: number | null = null;
  for (const a of askedAts) {
    const t = readMs(a);
    if (t !== null && (best === null || t > best)) best = t;
  }
  const day = kday(best);
  return day ? `AI 해석은 주 1회 작성, 최근 ${md(day)}` : 'AI 해석은 주 1회 작성';
}
