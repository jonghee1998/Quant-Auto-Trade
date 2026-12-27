// 숫자 표시 규칙: 값이 없거나 숫자가 아니면 "—". undefined·NaN을 화면에 내보내지 않는다.
export type Num = number | null | undefined;

const ok = (v: Num): v is number => typeof v === 'number' && Number.isFinite(v);

/** +1.2% / −3.4% (빈 값은 —). */
export function pct(v: Num, digits = 1): string {
  if (!ok(v)) return '—';
  const s = Math.abs(v).toFixed(digits);
  return (v > 0 ? '+' : v < 0 ? '−' : '') + s + '%';
}

/** 퍼센트 포인트 차이: +1.2%p */
export function pp(v: Num, digits = 1): string {
  return ok(v) ? pct(v, digits).replace('%', '%p') : '—';
}

/** 천 단위 구분 숫자 (빈 값은 —). */
export function num(v: Num, digits = 0): string {
  if (!ok(v)) return '—';
  return v.toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** 원화 금액 표시(천 단위 구분 + 원). */
export function won(v: Num): string {
  return ok(v) ? `${num(Math.round(v))}원` : '—';
}

/** 상승 빨강·하락 파랑·0/빈 값 회색 (한국식). */
export function tone(v: Num): 'up' | 'down' | 'flat' {
  if (!ok(v) || v === 0) return 'flat';
  return v > 0 ? 'up' : 'down';
}

/** '왜 올랐나' 제목: 오르면 up, 내리면 down, 0·빈 값·NaN은 flat(움직였다고만 말함). */
export function whyTitle(v: Num, up: string, down: string, flat: string): string {
  if (!ok(v) || v === 0) return flat;
  return v > 0 ? up : down;
}

/** 종목 상세의 기준일: 그 종목의 마지막 시세 날짜(YYYY-MM-DD)가 있으면 그것, 없으면 date, 둘 다 없으면 —. */
export function asOfText(asOf: unknown, date: string | undefined): string {
  if (typeof asOf === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(asOf)) return asOf;
  return date || '—';
}

/** '조금 불안' 표시: VIX 20 이상·VKOSPI 25 이상이고 오늘 변화가 있을 때만(변화 없음 = 새 값 대기 = 멈춘 값). */
export function isWarnLevel(id: string, value: Num, change: Num): boolean {
  if (!ok(value) || !ok(change)) return false;
  return (id === 'vix' && value >= 20) || (id === 'vkospi' && value >= 25);
}

/** 오늘 변화가 평소 하루 움직임(표준편차) 대비 큰지: |z| ≥ 2 → 큰 움직임. */
export function moveLabel(change: Num, dailyStd: Num): '평소 수준' | '큰 움직임' | '—' {
  if (!ok(change) || !ok(dailyStd) || dailyStd <= 0) return '—';
  return Math.abs(change / dailyStd) >= 2 ? '큰 움직임' : '평소 수준';
}

/** 지표 값의 소수 자리: 금리(%)는 둘째 자리, VIX·구리(달러/톤)는 첫째 자리, 지수·환율은 정수. (4.21%가 "4%"로 보이던 문제) */
export function quoteDigits(id: string, unit?: string): number {
  if (unit === '%') return 2;
  return id === 'vix' || id === 'vkospi' || id === 'copper' ? 1 : id === 'dollar' || id === 'wti' ? 2 : 0;
}

/** 글을 문장으로 나눈다(마침표·물음표·느낌표 뒤 공백 기준 — "5.2%" 같은 소수점은 끊지 않는다). */
export function sentences(text: string | null | undefined): string[] {
  return (text ?? '').split(/(?<=[.!?])\s+/).map((x) => x.trim()).filter(Boolean);
}

/** 재무를 따로 내지 않는 종목의 안내. 끝자리 규칙은 quant/kr/panel.py is_common과 같다(끝자리 '0'이 보통주). */
export function noFundText(market: string, code: string): string | null {
  return market === 'KR' && /^[0-9A-Z]{6}$/.test(code) && !code.endsWith('0') ? '우선주는 재무를 따로 내지 않아요' : null;
}

/** 분기가 있는데 모든 분기의 매출이 null이면 true(0은 숫자라 false). */
export function noRevenue(quarters: { revenue: number | null }[]): boolean {
  return quarters.length > 0 && quarters.every((q) => q.revenue == null);
}

/** 좁은 칸에 쓰는 짧은 이름: '미국 S&P 500 (SPY)' → 'S&P 500', '한국 코스피' → '코스피'. */
export function shortName(name: string): string {
  const s = name.replace(/\s*\([^)]*\)\s*/g, ' ').trim().replace(/^(미국|한국)\s+/, '');
  return s || name;
}
