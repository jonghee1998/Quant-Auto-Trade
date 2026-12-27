// 새 기준 4개 트랙 실험 기록. 시도·유망은 DB experiments에서 자동으로 채우고, AI 판정(lab_verdicts)에서 떨어진 것은 탈락이다(lib/labRecord.ts·lib/labRecordView.ts).
// TRACK_EXPS에는 옛 기록과 사람이 확인한 '통과'만 적고, 화면은 mergeExps로 둘을 합쳐 쓴다. 옛 기준 라운드 기록은 lib/labRounds.ts.

export type TrackId = 'rule' | 'ml' | 'dl' | 'etc';
export type TrackStatus = '통과' | '유망' | '탈락' | '무효';
export type TrackExp = { id: string; track: TrackId; name: string; status: TrackStatus; note: string; planIssue?: number; /** 같은 규칙을 새 기준으로 다시 잰 테스트 id */ remeasuredAs?: string };
export type CellClass = 'cand' | 'hold' | '';

export const TRACK_IDS: TrackId[] = ['rule', 'ml', 'dl', 'etc'];
export const TRACK_NAMES: Record<TrackId, string> = { rule: '룰 기반', ml: '머신러닝', dl: '딥러닝', etc: '그 외' };

export const TRACK_EXPS: TrackExp[] = [
  { id: 'R21_V1_VMT', track: 'rule', name: 'A1 밸류·모멘텀·추세 결합 (V1)', status: '유망', note: '21차 이관 · 기존 기준 탐색·검증 통과 · 새 기준 재측정 전', planIssue: 556, remeasuredAs: 'TK_RULE_1' },
];

/** 새 기준 테스트의 화면 이름(id는 quant/lab/track/spec.py REGISTRY). 여기 없는 id는 'TK_'를 뺀 글자로 보인다. */
export const TRACK_TEST_NAMES: Record<string, string> = {
  TK_RULE_1: '가치·모멘텀·추세 순위',
  TK_RULE_2: '퀄리티·저변동 모멘텀·추세',
  TK_RULE_3: '가치·모멘텀·추세 순위 + 시장 추세 필터',
  TK_RULE_4: '업종 10개 모멘텀·추세 순위',
  TK_RULE_10: '미국 주식 추세선 돌파',
  TK_RULE_11: '한국 주식 추세선 돌파',
  TK_ML_1: '릿지 회귀',
  TK_ML_2: '트리 부스팅',
  TK_ML_3: '트리 부스팅 + 거시 지표',
  TK_ML_5: '트리 부스팅 + 보유 보너스',
  TK_DL_1: 'MLP',
  TK_DL_2: '1D CNN',
  TK_DL_3: 'LSTM',
  TK_DL_4: '트랜스포머',
  TK_DL_5: 'softmax 비중',
  TK_ETC_5: '룰·트리 부스팅·트랜스포머 결합',
};

/** DB 기록(record)과 손으로 적은 줄을 합친다. DB를 못 읽었으면(null) null. 같은 규칙을 다시 잰 옛 줄은 빼고, 같은 id는 손으로 적은 줄이 이긴다. */
export function mergeExps(record: TrackExp[] | null, hand: TrackExp[] = TRACK_EXPS): TrackExp[] | null {
  if (record === null) return null;
  const inRecord = new Set(record.map((e) => e.id));
  const kept = hand.filter((e) => e.remeasuredAs === undefined || !inRecord.has(e.remeasuredAs));
  const inHand = new Set(kept.map((e) => e.id));
  return [...kept, ...record.filter((e) => !inHand.has(e.id))];
}

export const STEPS = [
  { n: 1, name: '탐색', en: 'In-sample', desc: '학습 구간 전략 개발', chips: ['학습 구간: 미국 ~1999'], tag: '유망', tagCls: 'warn', verdict: '학습 구간 성과 우수 · 숫자를 조금 바꿔도 유지' },
  { n: 2, name: '검증', en: 'Out-of-sample', desc: 'OOS 성과 검증', chips: ['미국 2000~2025', '→ 한국 2001~'], tag: '통과', tagCls: 'ok', verdict: 'OOS에서도 S&P 500 초과' },
  { n: 3, name: '실전 검증', en: 'Paper trading', desc: '실시간 모의매매', chips: ['실제 매수 조건 동일 적용'], tag: '', tagCls: '', verdict: '6개월 후 실제 투입' },
];

export const CRITERIA: [string, string[]][] = [
  ['목표', ['어느 시점에 시작해도', 'S&P 500 Buy & Hold', '대비 초과수익']],
  ['벤치마크', ['S&P 500 Buy & Hold', '(배당 재투자, 세후·비용 차감)']],
  ['평가 방식', ['3년 보유 성과', '시작 시점 1년씩 이동하며', '반복 측정']],
  ['통과 조건', ['전체 평균 세후 수익률 > 벤치마크', '(승률은 참고 지표)']],
  ['재학습', ['연 1회, 학습 기간 3종 비교', '(전체·최근 10년·최근 5년)']],
  ['손절', ['벤치마크 대비 −10%p 이탈 시 교체', '(S&P 500 포함)']],
  ['방어 자산', ['고를 종목이 없을 때', 'S&P 500 보유']],
  ['투자 대상', ['국내 주식·국내 ETF', '미국 주식·미국 ETF', '시점별 선택']],
  ['계좌', ['일반 계좌(위탁계좌) 하나', '한국·미국 주식·ETF 모두 거래']],
  ['비용·세금', ['매매 수수료·환전 비용', '일반 계좌 세금 전부 반영', '(해외 양도세 22%,', '미국 배당 원천징수 15% 등)']],
];

export const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 구간', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 겹치지 않게 나누면 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
];

export const COMMON: [string, string[]][] = [
  ['매매 대상', ['그 시점에 실제로 살 수 있던 종목만', '거래량 적은 종목 제외']],
  ['체결', ['장 마감 자료로 계산', '다음 날 가격으로 체결']],
  ['교체', ['순위가 조금 바뀐 정도로는 유지', '(수수료·세금 절약)']],
  ['시작 순서', ['자료가 긴 ETF·지수부터', '개별 주식은 재무제표 확보 후']],
];

export type TrackCard = { id: TrackId; name: string; desc: string; rows: [string, string[]][] };

export const TRACK_CARDS: TrackCard[] = [
  {
    id: 'rule', name: '① 룰 기반', desc: '검증된 투자 기준으로 점수 매겨 선택',
    rows: [
      ['점수 기준', ['최근 1년 상승세', '이익 대비 싼 정도', '회사 건전성', '덜 출렁임']],
      ['시장 하락 시', ['시장 전체가 내리막이면', 'S&P 500으로 피신']],
      ['채택 조건', ['조정하는 숫자 3개 이하', '숫자를 조금 바꿔도 성과 유지']],
    ],
  },
  {
    id: 'ml', name: '② 머신러닝', desc: '과거 정답으로 학습한 모델이 순위 예측',
    rows: [
      ['예측 대상(y)', ['다음 교체일까지 S&P보다', '더 오른 정도의 순위']],
      ['학습 방식', ['과거 매월 실제 순위를', '정답으로 학습']],
      ['입력(x)', ['가격 흐름', '재무제표(싼 정도·이익률·성장)', '금리·환율 등 시장 환경', '한국: 외국인·기관 매수']],
      ['채택 조건', ['단순 모델보다 나을 때만']],
    ],
  },
  {
    id: 'dl', name: '③ 딥러닝', desc: '날짜별 가격 원자료까지 쓰는 신경망 모델',
    rows: [
      ['예측 대상(y)', ['머신러닝과 동일', '(같은 대상이어야 비교 가능)']],
      ['입력(x)', ['머신러닝 입력 전부', '+ 최근 1년 날짜별 가격 원자료']],
      ['채택 조건', ['머신러닝보다 나을 때만']],
    ],
  },
  {
    id: 'etc', name: '④ 그 외', desc: '새로운 자료와 트랙 결합',
    rows: [
      ['입력', ['실적 발표 결과', '자사주 매입 공시', '뉴스 분위기']],
      ['트랙 결합', ['1~3번 트랙 점수를 합쳐 쓰는 방식 시험']],
    ],
  },
];

export type TrackCount = { track: TrackId; name: string; tries: number; promising: number; passed: number };

/** 트랙 4개 순서대로 시도·유망·통과 수와 합계. */
export function trackTally(exps: TrackExp[] = TRACK_EXPS): { rows: TrackCount[]; total: { tries: number; promising: number; passed: number } } {
  const rows = TRACK_IDS.map((track) => {
    const mine = exps.filter((e) => e.track === track);
    return {
      track,
      name: TRACK_NAMES[track],
      tries: mine.length,
      promising: mine.filter((e) => e.status === '유망').length,
      passed: mine.filter((e) => e.status === '통과').length,
    };
  });
  const total = rows.reduce((a, r) => ({ tries: a.tries + r.tries, promising: a.promising + r.promising, passed: a.passed + r.passed }), { tries: 0, promising: 0, passed: 0 });
  return { rows, total };
}

/** 네모 칸: 통과 → cand, 유망 → hold, 탈락 → 빈 글자. */
export function trackCells(track: TrackId, exps: TrackExp[] = TRACK_EXPS): CellClass[] {
  return exps.filter((e) => e.track === track).map((e) => (e.status === '통과' ? 'cand' : e.status === '유망' ? 'hold' : ''));
}

/** 주요 실험: 통과 → 유망 → 탈락 순서로 최대 3개, 그 뒤에 무효를 모두 붙인다(3개에 밀려 안 보이지 않게). */
export function trackHighlights(track: TrackId, exps: TrackExp[] = TRACK_EXPS): TrackExp[] {
  const mine = exps.filter((e) => e.track === track);
  const top = (['통과', '유망', '탈락'] as const).flatMap((s) => mine.filter((e) => e.status === s)).slice(0, 3);
  return [...top, ...mine.filter((e) => e.status === '무효')];
}
