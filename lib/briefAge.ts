import { filedDay } from './filingsView.ts';
import { addDays } from './streak.ts';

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

export function briefWords(state: BriefState) {
  if (state === 'ok') {
    return { brief: '오늘의 브리핑', change: '값 아래는 오늘 변화.', news: '오늘 뉴스', up: '오늘 왜 올랐나', down: '오늘 왜 내렸나', flat: '오늘 왜 움직였나' };
  }
  return { brief: '마지막 브리핑', change: '값 아래는 마지막 날 변화.', news: '마지막 뉴스', up: '마지막 날 왜 올랐나', down: '마지막 날 왜 내렸나', flat: '마지막 날 왜 움직였나' };
}
