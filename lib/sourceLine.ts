const SOURCE: Record<string, string> = {
  spx: 'Tiingo(미국 ETF 종가)', ndx: 'Tiingo(미국 ETF 종가)', korea: '금융위원회 지수시세(data.go.kr)', kosdaq: '금융위원회 지수시세(data.go.kr)',
  vkospi: '금융위원회 지수시세(data.go.kr)', usdkrw: 'FRED(발표일 기준)', vix: 'FRED(발표일 기준)',
  copper: 'Westmetall(LME 현금가, 참고용·다음 날 반영)', dollar: 'FRED(발표일 기준, 매주 발표)', us10y: 'FRED(발표일 기준)',
  wti: 'FRED(발표일 기준)',
};

/** 지표 화면 맨 아래 출처 줄. usdkrw의 source가 'ecb'일 때만 유럽중앙은행 글이고, 나머지는 id별 표 그대로. */
export function sourceLine(id: string, source?: unknown): string {
  if (id === 'usdkrw' && source === 'ecb') return '출처: 유럽중앙은행(ECB) 기준환율로 계산, 평일마다 발표. 화면용이고 백테스트에는 쓰지 않아요.';
  return `출처: ${Object.hasOwn(SOURCE, id) ? SOURCE[id] : 'FRED'}.${id === 'copper' ? '' : ' 백테스트는 발표일 이후에만 이 값을 씁니다.'}`;
}
