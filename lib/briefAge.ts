import { filedDay } from './filingsView.ts';
import { addDays, kstToday } from './streak.ts';

/** 미국 시세 기준일이 이만큼보다 많은 평일 동안 멈추면 화면이 멈춤으로 본다. quant/snapshot.py의 STOP_SESSIONS와 같은 값이다(휴장일 달력 없이 평일 수로 센다). */
export const STALE_WEEKDAYS = 3;

export type BriefState = 'ok' | 'stale' | 'unknown';

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * 기준일(asOf, 미국 시세 마지막 날)과 지금(nowMs)으로 요약이 멈췄는지 본다.
 * 오늘은 미국 동부 날짜. 기준일 다음 날부터 오늘 전날까지(양끝 제외) 평일 수가 STALE_WEEKDAYS보다 많으면 'stale'.
 * 기준일을 모르거나 이상하면 'unknown'(정상으로 치지 않는다). 예외를 던지지 않는다.
 */
export function briefState(asOf: unknown, nowMs: number): BriefState {
  try {
    if (typeof asOf !== 'string' || !DAY.test(asOf)) return 'unknown';
    if (typeof nowMs !== 'number' || !Number.isFinite(nowMs)) return 'unknown';
    if (Math.abs(nowMs) > 8.64e15) return 'unknown';
    if (addDays(asOf, 0) !== asOf) return 'unknown'; // 없는 날짜
    const today =filedDay('US', new Date(nowMs).toISOString());
    if (!today || asOf > today) return 'unknown';
    let weekdays = 0;
    for (let day = addDays(asOf, 1); day < today; day = addDays(day, 1)) {
      const w = new Date(`${day}T00:00:00Z`).getUTCDay();
      if (w !== 0 && w !== 6) weekdays += 1;
      if (weekdays > STALE_WEEKDAYS) return 'stale';
    }
    return 'ok';
  } catch {
    return 'unknown';
  }
}

export function staleNote(state: BriefState, asOf: string): string | null {
  if (state === 'ok') return null;
  if (state === 'stale') return `미국 시세가 ${asOf}에서 멈춰 있어요. 아래 값과 글은 최신이 아닐 수 있어요.`;
  return '데이터 기준일을 확인하지 못했어요. 아래 값이 최신이 아닐 수 있어요.';
}

export function dotColor(sample: boolean, state: BriefState): string {
  if (sample) return 'var(--edge)';
  return state === 'ok' ? 'var(--ok)' : 'var(--amber)';
}

function realDay(day: unknown): day is string {
  try {
    return typeof day === 'string' && DAY.test(day) && addDays(day, 0) === day;
  } catch {
    return false;
  }
}

/** 실제로 있는 'YYYY-MM-DD'면 'M월 D일'(앞 0 없음), 아니면 null. */
export function dayText(day: unknown): string | null {
  if (!realDay(day)) return null;
  return `${Number(day.slice(5, 7))}월 ${Number(day.slice(8, 10))}일`;
}

export type QuoteDay = 'same' | 'other' | 'unknown';

/** 지표 값의 날짜가 요약 기준일과 같은지. 어느 쪽이든 날짜가 아니면 'unknown', 앞·뒤 모두 다르면 'other'. */
export function quoteDay(date: unknown, asOf: unknown): QuoteDay {
  if (!realDay(date) || !realDay(asOf)) return 'unknown';
  return date === asOf ? 'same' : 'other';
}

/** 기준일과 다른 날의 값이면 설명 앞에 'M월 D일 값 · '을 붙인다. change가 null(새 값 대기)이면 note에 이미 날짜가 있어 붙이지 않는다. */
export function withDay(text: string, date: unknown, asOf: unknown, change: unknown): string {
  if (quoteDay(date, asOf) !== 'other') return text;
  if (typeof change !== 'number' || !Number.isFinite(change)) return text;
  return `${dayText(date)} 값 · ${text}`;
}

/**
 * 날짜 글: 한국 시각으로 정말 오늘이면 '오늘', 아니면 'M월 D일'. 날짜가 아니면 null.
 * nowMs가 유한한 숫자가 아니거나 날짜로 바꿀 수 없으면 '오늘'로 치지 않는다.
 */
export function dayWord(day: unknown, nowMs: unknown): string | null {
  const text = dayText(day);
  if (text === null) return null;
  try {
    if (typeof nowMs === 'number' && Number.isFinite(nowMs) && Math.abs(nowMs) <= 8.64e15 && day === kstToday(nowMs)) return '오늘';
  } catch {
    // 날짜로 바꿀 수 없으면 오늘이 아니다
  }
  return text;
}

/** 홈 지표 목록 아래 안내. days는 quoteDay 결과 목록. */
export function changeNote(state: BriefState, days: QuoteDay[], asOf: unknown, nowMs: unknown): string {
  if (!days.length) return briefWords(state, asOf, nowMs).change;
  const base = days.includes('unknown') ? briefWords('unknown', asOf, nowMs).change : briefWords(state, asOf, nowMs).change;
  return days.includes('other') ? `${base} 날짜가 적힌 지표는 그날 변화예요.` : base;
}

/** 지표 화면 이유 카드 제목(오름·내림·같음). */
export function quoteWords(state: BriefState, a: { date: unknown; asOf: unknown; hasWhy: boolean; written: unknown; nowMs: unknown }) {
  const { date, asOf, hasWhy, written, nowMs } = a;
  const dd = dayText(date);
  const wd = dayText(written);
  if (hasWhy && wd && dd && written !== date) {
    const t = `${wd} 왜 움직였나`;
    return { up: t, down: t, flat: t };
  }
  const k = quoteDay(date, asOf);
  if (k === 'unknown' || (hasWhy && !wd)) {
    const w = briefWords('unknown', asOf, nowMs);
    return { up: w.up, down: w.down, flat: w.flat };
  }
  const w = dayWord(date, nowMs);
  return { up: `${w} 왜 올랐나`, down: `${w} 왜 내렸나`, flat: `${w} 왜 움직였나` };
}

export function briefWords(state: BriefState, asOf: unknown, nowMs: unknown) {
  const w = dayWord(asOf, nowMs);
  if (state === 'ok' && w) {
    return {
      brief: w === '오늘' ? '오늘의 브리핑' : `${w} 브리핑`, change: `값 아래는 ${w} 변화.`, news: '최근 뉴스',
      up: `${w} 왜 올랐나`, down: `${w} 왜 내렸나`, flat: `${w} 왜 움직였나`,
    };
  }
  return { brief: '마지막 브리핑', change: '값 아래는 마지막 날 변화.', news: '마지막 뉴스', up: '마지막 날 왜 올랐나', down: '마지막 날 왜 내렸나', flat: '마지막 날 왜 움직였나' };
}
