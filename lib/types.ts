// 화면 데이터 타입.
export type Quote = { id: string; name: string; value: number | null; unit?: string; change: number | null; changeText?: string; dailyStd: number | null; m1: number | null; y1: number | null; note?: string; searchOnly?: boolean; /** 마지막 값의 날짜(YYYY-MM-DD). 옛 요약에는 없다 */ date?: string; /** 값의 출처 이름(예: 'ecb'). 옛 요약에는 없다 */ source?: string };
export type Bench = Record<'US' | 'KR' | 'W', (number | null)[]>;
export type Item = { code: string; name: string; kind: '업종' | '주식' | '나라'; market: 'US' | 'KR' | 'W'; r: [number | null, number | null, number | null] };
export type Signal = { key: 'trend' | 'breadth' | 'risk'; title: string; good: boolean | null; text: string };
export type Signals = { state: 'green' | 'yellow' | 'red' | null; good: number; items: Signal[] };
export type Coverage = Record<string, { shown: number; total?: number; note?: string }>;
export type NewsLink = { name: string; url: string };
export type AiNews = { id: string; cat: string; title: string; summary: string[]; meaning: string; where: string; outlets: number; links: NewsLink[] };
export type AiWhy = { line: string; text: string; tags: string[]; confidence: '높음' | '보통' | '낮음'; evidence: { type: string; label: string; url: string | null }[] };
/** 종목 설명 표(stock_notes)의 글 하나: 글 + 쓴 때(UTC 글자, 모르면 빈 글) + 그 글을 쓴 시세 날짜 */
export type StockNote = AiWhy & { askedAt: string; priceDay?: string };
/** 지켜볼 일. 예전 글에는 what·why만 있다. */
export type AiNext = { what: string; why?: string; when?: string; expect?: string; good?: string; bad?: string };
export type AiQuoteWhy = { line: string; text: string; evidence: (AiWhy['evidence'][number] & { /** 근거 기사 날짜 */ date?: string })[] };
export type Ai = {
  generatedAt?: string;
  today?: { what: string; why: string; why_news: string[]; next: AiNext[] };
  market?: { us: string; kr: string };
  news?: AiNews[];
  /** 지표별 '오늘 왜 움직였나' (키 = 지표 id) */
  quoteWhy?: Record<string, AiQuoteWhy>;
  /** 지표별 글을 쓴 때의 값 날짜(키 = 지표 id) */
  quoteDates?: Record<string, string>;
  /** 어느 날 데이터로 쓴 글인가 */
  date?: string;
};
