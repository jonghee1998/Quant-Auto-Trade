// 종목 ☆를 누른 뒤의 안내 문구(순수 함수 — 화면과 테스트가 같이 쓴다).
export type WatchHintMsg = { text: string; login: boolean } | null;

/** was→on 바뀜과 로그인 여부로 안내를 고른다. 켤 때만 안내, 끄면 지운다. */
export function watchHint(was: boolean, on: boolean, account: boolean): WatchHintMsg {
  if (!on || was) return null;
  return account
    ? { text: '담았어요. 내일부터 이 종목의 주요 사건이 차트에 점으로 붙어요(하루 찾는 양이 정해져 있어 며칠 걸릴 수 있어요).', login: false }
    : { text: '이 기기에만 담았어요. 로그인하면 이 종목의 주요 사건도 다음 날부터 차트에 붙어요.', login: true };
}
