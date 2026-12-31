import { filedDay } from './filingsView.ts';
import { addDays, kstToday } from './streak.ts';

export type BriefState = 'ok' | 'stale' | 'unknown';

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * 미국 시세가 늦는지 한 곳에서 정한다. asOf는 미국 시세 마지막 날, gap은 payload.gap, nowMs는 지금.
 * 미국 gap에서 gapNotes 줄이 '값 늦음'으로 적는 날이 하나라도 있으면 'stale', 없고 '까닭 모름'인 날이 있으면 'unknown', 나머지 'ok'.
 * 기준일이 날짜가 아니거나 오늘(미국 동부)보다 뒤, 시각이 이상, 미국 gap이 없거나 모양이 틀려도 'unknown'. 한국 gap은 보지 않는다. 예외를 던지지 않는다.
 */
export function briefState(asOf: unknown, gap: unknown, nowMs: number): BriefState {
  try {
    if (typeof asOf !== 'string' || !DAY.test(asOf)) return 'unknown';
    if (typeof nowMs !== 'number' || !Number.isFinite(nowMs)) return 'unknown';
    if (Math.abs(nowMs) > 8.64e15) return 'unknown';
    if (addDays(asOf, 0) !== asOf) return 'unknown'; // 없는 날짜
    const usToday = filedDay('US', new Date(nowMs).toISOString());
    if (!usToday || asOf > usToday) return 'unknown';
    const today = gapToday(nowMs);
    if (!today || !isRec(gap)) return 'unknown';
    const us = gapItems(gap.US, today);
    if (!us) return 'unknown';
    if (us.items.some((i) => i.kind === 'late')) return 'stale';
    if (us.items.some((i) => i.kind === 'unknown')) return 'unknown';
    return 'ok';
  } catch {
    return 'unknown';
  }
}

export function staleNote(state: BriefState, asOf: string): string | null {
  if (state === 'ok') return null;
  const day = dayText(asOf);
  if (state === 'stale' && day) return `미국 시세 늦음. 아래 값과 글은 ${day} 기준`;
  return '시세가 최신인지 모름. 아래 값은 최신 아닐 수 있음';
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
export function changeNote(days: QuoteDay[], asOf: unknown, nowMs: unknown): string {
  const base = days.includes('unknown') ? UNKNOWN_WORDS.change : briefWords(asOf, nowMs).change;
  return days.includes('other') ? `${base} 날짜가 적힌 지표는 그날 변화.` : base;
}

/** 지표 화면 이유 카드 제목(오름·내림·같음). */
export function quoteWords(a: { date: unknown; asOf: unknown; hasWhy: boolean; written: unknown; nowMs: unknown }) {
  const { date, hasWhy, written, nowMs } = a;
  const dd = dayText(date);
  const wd = dayText(written);
  if (hasWhy && wd && dd && written !== date) {
    const t = `${wd} 왜 움직였나`;
    return { up: t, down: t, flat: t };
  }
  if (!dd || (hasWhy && !wd)) return { up: UNKNOWN_WORDS.up, down: UNKNOWN_WORDS.down, flat: UNKNOWN_WORDS.flat };
  const w = dayWord(date, nowMs);
  return { up: `${w} 왜 올랐나`, down: `${w} 왜 내렸나`, flat: `${w} 왜 움직였나` };
}

/** 지표에 AI 글이 없을 때의 빈 글. 그 지표를 물은 값 날짜(written)가 지금 값 날짜(date)와 같으면 물어봤는데 이유가 없는 것, 다르거나 모르면 아직 안 쓴 것. */
export function noWhyText(date: unknown, written: unknown): string {
  return typeof date === 'string' && date !== '' && written === date ? '뚜렷한 이유 없음' : '작성 전. 다음 브리핑 때 작성';
}

const UNKNOWN_WORDS = { brief: '브리핑 (날짜 모름)', change: '값 아래 변화의 날짜 모름.', news: '최근 뉴스', up: '왜 올랐나 (날짜 모름)', down: '왜 내렸나 (날짜 모름)', flat: '왜 움직였나 (날짜 모름)' };

/** 날짜를 알면 그 날짜(한국 시각 오늘이면 '오늘'), 모를 때만 '날짜 모름'. 늦음 여부는 staleNote가 말한다. */
export function briefWords(asOf: unknown, nowMs: unknown) {
  const w = dayWord(asOf, nowMs);
  if (!w) return UNKNOWN_WORDS;
  return {
    brief: w === '오늘' ? '오늘의 브리핑' : `${w} 브리핑`, change: `값 아래는 ${w} 변화.`, news: '최근 뉴스',
    up: `${w} 왜 올랐나`, down: `${w} 왜 내렸나`, flat: `${w} 왜 움직였나`,
  };
}

/** 하루가 바뀌는 한국 시각(시). 그때 전날 미국 장과 밤 수집이 모두 끝나 있다(밤 수집은 새벽 1시 50분 무렵에 끝난 적이 있어 0시에 나누지 않는다). */
export const DAY_STARTS_HOUR = 6;

/** '오늘'(한국 시각, 오전 DAY_STARTS_HOUR시에 바뀜) 'YYYY-MM-DD'. 시각이 이상하면 null. */
export function gapToday(nowMs: unknown): string | null {
  try {
    if (typeof nowMs !== 'number' || !Number.isFinite(nowMs) || Math.abs(nowMs) > 8.6e15) return null;
    return kstToday(nowMs - DAY_STARTS_HOUR * 3600e3);
  } catch {
    return null;
  }
}

/** '늦음' 판단 하나: 거래일 값이 들어올 날(due)이 오늘보다 앞이면 늦음. 오늘 들어올 값은 아직 늦지 않았다. */
export function isLate(due: string, today: string): boolean {
  return due < today;
}

type GapKind = 'closed' | 'due' | 'late' | 'unknown';
type GapItem = { day: string; kind: GapKind; label: string };

const isRec = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const MAX_GAP_ROWS = 60;
const month = (d: string) => Number(d.slice(5, 7));
const dnum = (d: string) => Number(d.slice(8, 10));
/** 앞에 적은 날(prev)과 달이 다를 때만 달을 붙인 'M월 D일' / 'D일'. */
const dayIn = (d: string, prev: string) => (month(d) === month(prev) ? `${dnum(d)}일` : `${month(d)}월 ${dnum(d)}일`);

/** 한 나라의 gap 목록 → 오늘 기준으로 보여 줄 날들. 날짜가 이상한 칸이 있으면 null(그 나라 줄을 안 보인다). */
function gapItems(rows: unknown, today: string): { last: string; items: GapItem[] } | null {
  if (!Array.isArray(rows) || rows.length === 0) return null;
  const items: GapItem[] = [];
  let first = '';
  for (const r of rows.slice(0, MAX_GAP_ROWS)) {
    if (!isRec(r) || !realDay(r.date)) return null;
    if (!first) first = r.date;
    if (r.date > today) continue;
    const closed = typeof r.closed === 'string' && r.closed.trim() !== '' ? r.closed.trim() : null;
    if (closed) { items.push({ day: r.date, kind: 'closed', label: closed }); continue; }
    if (r.date === today) continue; // 오늘 장은 아직 안 끝났다
    if (!realDay(r.due)) { items.push({ day: r.date, kind: 'unknown', label: '까닭 모름' }); continue; }
    if (isLate(r.due, today)) items.push({ day: r.date, kind: 'late', label: '값 늦음' });
    else items.push({ day: r.date, kind: 'due', label: `값 ${r.due === today ? '오늘' : dayIn(r.due, r.date)} 예정` });
  }
  return { last: addDays(first, -1), items };
}

/** 이어진 날의 까닭이 같으면 묶고, 이어 쉬는 묶음의 끝에 ' 휴장'을 붙인 글. */
function gapText(last: string, items: GapItem[]): string {
  const groups: { from: string; to: string; kind: GapKind; label: string }[] = [];
  for (const it of items) {
    const g = groups[groups.length - 1];
    if (g && g.kind === it.kind && g.label === it.label && addDays(g.to, 1) === it.day) g.to = it.day;
    else groups.push({ from: it.day, to: it.day, kind: it.kind, label: it.label });
  }
  const parts: string[] = [];
  let prev = last;
  groups.forEach((g, i) => {
    let when = dayIn(g.from, prev);
    if (g.to !== g.from) {
      when = month(g.to) === month(g.from) ? `${when.slice(0, -1)}~${dnum(g.to)}일` : `${when}~${dayIn(g.to, g.from)}`;
    }
    const next = groups[i + 1];
    const endOfRest = g.kind === 'closed' && !(next && next.kind === 'closed' && addDays(g.to, 1) === next.from);
    parts.push(`${when} ${g.label}${endOfRest ? ' 휴장' : ''}`);
    prev = g.to;
  });
  return parts.join(', ');
}

/**
 * 시장 화면 브리핑 날짜 아래 '값이 없는 날의 까닭' 줄(0~2줄). gap은 payload.gap(달력으로 아는 것), 때는 nowMs로만 정한다.
 * 오늘 앞의 날은 모두, 오늘은 쉬는 날일 때만 적는다. 두 나라 글이 같으면 '미국·한국 …' 한 줄.
 * 이상한 값은 그 나라 줄만 뺀다. 예외를 던지지 않는다.
 */
export function gapNotes(gap: unknown, nowMs: unknown): string[] {
  try {
    const today = gapToday(nowMs);
    if (!today || !isRec(gap)) return [];
    const texts: [string, string][] = [];
    for (const [key, name] of [['US', '미국'], ['KR', '한국']] as const) {
      try {
        const g = gapItems(gap[key], today);
        if (g && g.items.length) texts.push([name, gapText(g.last, g.items)]);
      } catch {
        // 이 나라만 뺀다
      }
    }
    if (texts.length === 2 && texts[0][1] === texts[1][1]) return [`미국·한국 ${texts[0][1]}`];
    return texts.map(([n, t]) => `${n} ${t}`);
  } catch {
    return [];
  }
}
