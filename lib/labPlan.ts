// 시안 문구 — 출처: PM 조사(2026-12, 실험실 새 기준 토의). 낙폭 수치(1963~2024 미국)와 고정 10% 손절 짝 비교 결과는 docs/LAB_RESULTS.md·LAB_FORECAST.md에 아직 적혀 있지 않은 PM 조사 값이다. 678번은 docs/LAB_RESULTS.md·labTrials()와 같다.

export type LabPair = readonly [string, string];

export type LabVerdict = '통과' | '가능성' | '탈락';

export type LabExp = { id: string; name: string; v: LabVerdict; note: string };

export type LabBranch = {
  name: string;
  idea: string;
  inputs: string;
  picks: string;
  retrain: string;
  next: readonly [LabPair, LabPair];
  exps: readonly LabExp[];
};

export const LAB_RULES: readonly LabPair[] = [
  ['목표', '언제 시작해도 S&P 500을 쭉 들고 있는 것보다 더 벌기'],
  ['비교 대상', '구간 첫날 S&P 500을 사서 끝까지 보유(배당 재투자)'],
  ['구간', '3년, 시작일을 1년씩 밀며 여러 번'],
  ['판정', '구간 평균 수익이 S&P보다 높으면 후보, 이긴 횟수는 참고로만'],
  ['재학습', '1년에 한 번, 학습 자료 전부·최근 10년·최근 5년 세 판 비교'],
  ['손절', '산 뒤 S&P보다 10%p 넘게 더 빠지면 로직이 고르는 다른 것(S&P 포함)으로 갈아타기'],
  ['비용', '거래 비용만, 연금저축·ISA라 세금은 판정에서 뺌'],
  ['실제 매수', '국내 상장 ETF와 한국 주식'],
];

export const LAB_FLOW: readonly LabPair[] = [
  ['찾기', '미국 1940년대~1999년 시작 구간, 50번 넘게'],
  ['확인', '미국 2000~2025년 시작 23번, 한국 2001년부터(원화로 바꾼 S&P와 비교)'],
  ['실시간 기록', '돈 안 넣고 실제 시장에서'],
];

export const LAB_WHY: readonly LabPair[] = [
  ['새 기준', '옛 기준은 시도 678번에도 통과가 거의 없었고 1년마다 다시 배우는 운영과 맞지 않았음'],
  ['3년 구간', '호황과 불황이 한 번쯤 들어가는 길이'],
  ['1년씩 밀기', '확인 구간만 23번 잴 수 있음, 겹치지 않게 재면 8번뿐이라 운이 크게 섞임'],
  ['낙폭', '1963~2024 미국에서 덜 흔들린 20%는 연 11.2%, 제일 흔들린 20%는 연 5.6% — 크게 흔들린다고 더 벌지 않음'],
  ['손절 방식', '고정 10% 손절은 짝 비교에서 수익이 줄어 안 씀, 대신 S&P 대비 10%p'],
  ['세금 제외', '연금저축·ISA는 팔 때마다 세금이 붙지 않음'],
];

export const LAB_BRANCHES: readonly LabBranch[] = [
  {
    name: '규칙으로 사고팔기',
    idea: '사람이 정한 점수 규칙으로 묶음을 고름',
    inputs: '오름세·추세, 싼 정도, 금리·수출 같은 경기 지표',
    picks: '미국 업종·스타일 묶음 6~10개 중 상위 2~3개',
    retrain: '규칙은 그대로, 조절값만 미리 정한 후보 중 1년마다 다시 고름',
    next: [
      ['추세만 + S&P 대비 손절', '가장 단순한 비교판, 이걸 못 이기면 점수 규칙은 의미 없음'],
      ['A1 새 기준 재측정', '3년 구간 평균으로 다시 잼'],
    ],
    exps: [
      {
        id: 'R21_V1_VMT',
        name: 'A1 가치·오름세·추세 점수(V1)',
        v: '가능성',
        note: '21차에서 옮겨 옴. 옛 기준 발견·확인 통과, 새 기준 재측정 전',
      },
    ],
  },
  {
    name: '머신러닝',
    idea: '지표 여러 개로 다음 3개월에 나을 묶음 순서를 학습',
    inputs: '묶음별 지표 20~40개(여러 기간 오름세, 흔들림, 싼 정도, 금리·환율)',
    picks: '다음 3개월 S&P보다 나을 순서대로 상위 2~3개',
    retrain: '1년에 한 번, 학습 자료 세 판 비교',
    next: [
      ['업종 묶음 순위 매기기(나무 모형)', '그래디언트 부스팅으로 순위만 예측'],
      ['같은 자료로 단순 회귀', '나무 모형이 이걸 못 이기면 버림'],
    ],
    exps: [],
  },
  {
    name: '딥러닝',
    idea: '가격·지표의 흐름을 그대로 넣어 비중을 정함',
    inputs: '묶음별 가격·지표의 최근 1~3년 흐름',
    picks: '묶음 비중(합 100%)',
    retrain: '1년에 한 번, 시작값을 5번 바꿔 돌린 평균으로 판정',
    next: [
      ['작은 시계열 신경망(LSTM)', '비중을 직접 학습'],
      ['머신러닝 첫 실험과 맞대기', '자료가 적어 머신러닝보다 나을 때만 남김'],
    ],
    exps: [],
  },
  {
    name: '그 외',
    idea: '뉴스·공시 점수, 여러 갈래 후보 섞기',
    inputs: '뉴스·공시 점수, 다른 갈래 후보의 신호',
    picks: '한국 업종·종목, 또는 갈래를 섞은 비중',
    retrain: '뉴스는 과거 자료가 짧아 찾기 대신 실시간 기록부터',
    next: [
      ['뉴스 점수로 한국 업종 기울이기', '돈 안 넣고 실시간 기록으로 시작'],
      ['세 갈래 후보 반씩 섞기', '갈래마다 후보가 생긴 뒤에'],
    ],
    exps: [],
  },
];

// 갈래마다 실험이 수백 개가 돼도 화면은 이 숫자로 보여 준다.
export function branchTally(b: Pick<LabBranch, 'exps'>): { tried: number; promising: number; passed: number } {
  return {
    tried: b.exps.length,
    promising: b.exps.filter((e) => e.v === '가능성').length,
    passed: b.exps.filter((e) => e.v === '통과').length,
  };
}
