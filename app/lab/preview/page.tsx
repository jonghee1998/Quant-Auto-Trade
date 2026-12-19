import type { ReactNode } from 'react';
import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면에 보일 글은 모두 이 파일 안 고정 글이다. 숫자(678·11.2·5.6·23·8)는 PM 조사 값 그대로.

type Status = '통과' | '유망' | '탈락';
type TrackExp = { name: string; status: Status; note: string };
type Track = {
  name: string;
  line: string;
  input: ReactNode;
  target: string;
  retrain: ReactNode;
  next: string[];
  exps: TrackExp[];
};

/** 줄 중간에서 끊기면 안 되는 묶음 */
const N = ({ children }: { children: ReactNode }) => <span style={{ whiteSpace: 'nowrap' }}>{children}</span>;

/** 한 줄 글: 줄 폭이 모자라면 띄어쓰기에서만 넘기고, 묶음(S&P 500·−10%p·연도 범위 등)은 끊지 않는다 */
const KEEP = /(S&P 500 Buy & Hold|S&P 500|Buy & Hold|−10%p|\d{4}~(?:\d{4})?|~\d{4}|22%,|15% 등\))/;
const L = ({ children }: { children: string }) => (
  <>{children.split(KEEP).map((s, i) => (i % 2 ? <N key={i}>{s}</N> : s))}</>
);

const CELL:Record<Status, string> = { 통과: 'cand', 유망: 'hold', 탈락: '' };

const TRACKS: Track[] = [
  {
    name: '룰 기반',
    line: '사전에 정한 점수 규칙으로 자산군 선택',
    input: <><L>모멘텀·추세, 밸류에이션(BE/ME)</L><br /><L>금리·수출 등 매크로</L></>,
    target: '미국 섹터·스타일 6~10개 중 상위 2~3개',
    retrain: <><L>규칙 고정</L><br /><L>파라미터만 사전 후보 중 연 1회 재선택</L></>,
    next: ['추세 + 상대 손절: 최소 비교 기준(baseline)', 'A1 재측정: 3년 롤링 평균으로 재평가'],
    exps: [{ name: 'A1 밸류·모멘텀·추세 결합 (V1)', status: '유망', note: '21차 이관 · 기존 기준 탐색·검증 통과 · 새 기준 재측정 전' }],
  },
  {
    name: '머신러닝',
    line: '다중 팩터로 향후 3개월 상대 성과 순위 예측',
    input: <><L>자산군별 팩터 20~40개</L><br /><L>(기간별 모멘텀, 변동성, 밸류에이션, 금리·환율)</L></>,
    target: '3개월 기대 초과수익 상위 2~3개',
    retrain: <L>연 1회, 학습 윈도 3종 비교</L>,
    next: ['섹터 순위 예측 (Gradient Boosting): 순위만 예측', '선형 회귀 기준선: GBM이 못 넘으면 폐기'],
    exps: [],
  },
  {
    name: '딥러닝',
    line: '시계열 원자료로 비중 직접 학습',
    input: '자산군별 가격·지표 최근 1~3년 시계열',
    target: '자산군 비중 (합 100%)',
    retrain: <L>연 1회, 시드 5개 평균으로 판정</L>,
    next: ['소형 시계열 모델 (LSTM): 비중 직접 학습', '머신러닝 대비 비교: 데이터가 적어 ML을 넘을 때만 유지'],
    exps: [],
  },
  {
    name: '그 외',
    line: '뉴스·공시 점수와 트랙 간 결합',
    input: '뉴스·공시 감성 점수, 타 트랙 신호',
    target: '국내 섹터·종목, 또는 트랙 결합 비중',
    retrain: <><L>뉴스는 과거 데이터가 짧아</L><br /><L>탐색 생략, 실전 검증부터</L></>,
    next: ['뉴스 점수 기반 국내 섹터 틸트: 무주문 실시간 기록으로 시작', '트랙 앙상블 (동일 비중): 트랙별 유망 후보 확보 후'],
    exps: [],
  },
];

const FLOW: { name: string; en: string; desc: string; range: ReactNode[] }[] = [
  { name: '탐색', en: 'In-sample', desc: '학습 구간 전략 개발', range: [<N key="a">(학습 구간: 미국 ~1999)</N>] },
  {
    name: '검증', en: 'Out-of-sample', desc: 'OOS 성과 검증',
    range: [<N key="a">(검증 구간: 미국 2000~2025</N>, <N key="b">→ 한국 2001~)</N>],
  },
  { name: '실전 검증', en: 'Paper trading', desc: '실시간 모의매매', range: [<N key="a">(실제 매수 조건 동일 적용)</N>] },
];

const CRITERIA: [string, ReactNode][] = [
  ['목표', <><L>어느 시점에 시작해도</L><br /><L>S&P 500 Buy & Hold 대비 초과수익</L></>],
  ['벤치마크', <><L>S&P 500 Buy & Hold</L><br /><L>(배당 재투자, 세후·비용 차감)</L></>],
  ['평가 방식', <><L>3년 보유 성과</L><br /><L>시작 시점 1년씩 이동하며 반복 측정</L></>],
  ['통과 조건', <><L>{'전체 평균 세후 수익률 > 벤치마크'}</L><br /><L>(승률은 참고 지표)</L></>],
  ['재학습', <><L>연 1회, 학습 기간 3종 비교</L><br /><L>(전체·최근 10년·최근 5년)</L></>],
  ['손절', <><L>벤치마크 대비 −10%p 이탈 시 교체</L><br /><L>(S&P 500 포함)</L></>],
  ['투자 대상', <><L>국내 주식·국내 ETF</L><br /><L>미국 주식·미국 ETF, 시점별 선택</L></>],
  ['계좌', <><L>국내 자산: 연금저축·ISA</L><br /><L>미국 자산: 해외주식 계좌</L></>],
  ['비용·세금', <><L>매매 수수료·환전 비용</L><br /><L>계좌별 세금 전부 반영</L><br /><L>(해외 양도세 22%,</L><br /><L>미국 배당 원천징수 15% 등)</L></>],
];

const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 롤링', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 비중첩 분할은 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
];

const count = (t: Track, s: Status) => t.exps.filter((e) => e.status === s).length;
const KV = (w: number) => ({ display: 'grid', gridTemplateColumns: `${w}px minmax(0,1fr)`, columnGap: 10 }) as const;

export default function LabPreviewPage() {
  const tally = labTally();
  const trials = labTrials();
  const sum = (s: Status) => TRACKS.reduce((a, t) => a + count(t, s), 0);
  const total = TRACKS.reduce((a, t) => a + t.exps.length, 0);

  return (
    <main className="page" style={{ wordBreak: 'keep-all' }}>
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>모든 진입 시점에서 S&amp;P 500 Buy &amp; Hold를 넘는 전략 탐색</p>
      </div>

      <section className="card dark">
        <h2 style={{ fontSize: 16, fontWeight: 600 }}>트랙별 현황</h2>
        <table style={{ width: '100%', marginTop: 10, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="sub" style={{ textAlign: 'right' }}>
              <th style={{ textAlign: 'left', fontWeight: 500, padding: '4px 0' }}>트랙</th>
              <th style={{ fontWeight: 500 }}>시도</th>
              <th style={{ fontWeight: 500 }}>유망</th>
              <th style={{ fontWeight: 500 }}>통과</th>
            </tr>
          </thead>
          <tbody>
            {TRACKS.map((t) => (
              <tr key={t.name} style={{ textAlign: 'right', borderTop: '1px solid var(--dark-line)' }}>
                <td style={{ textAlign: 'left', padding: '8px 0' }}>{t.name}</td>
                <td>{t.exps.length}</td><td>{count(t, '유망')}</td><td>{count(t, '통과')}</td>
              </tr>
            ))}
            <tr style={{ textAlign: 'right', borderTop: '1px solid var(--dark-line)', fontWeight: 600 }}>
              <td style={{ textAlign: 'left', padding: '8px 0' }}>합계</td>
              <td>{total}</td><td>{sum('유망')}</td><td>{sum('통과')}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2 style={{ fontSize: 16, fontWeight: 600 }}>검증 기준</h2>
        <div style={{ marginTop: 10 }}>
          {FLOW.map((f, i) => (
            <div key={f.name}>
              {i > 0 && <div aria-hidden="true" style={{ width: 1, height: 14, margin: '4px 0 4px 10px', background: 'var(--edge)' }} />}
              <div style={{ display: 'grid', gridTemplateColumns: '92px minmax(0,1fr)', columnGap: 10, alignItems: 'baseline' }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14 }}><N>{f.name}</N></div>
                  <div className="sub" style={{ fontSize: 11.5 }}><N>{f.en}</N></div>
                </div>
                <div style={{ fontSize: 13.5, lineHeight: 1.5 }}>
                  <div><N>{f.desc}</N></div>
                  {f.range.map((r, j) => <div key={j} className="sub" style={{ fontSize: 12.5 }}>{r}</div>)}
                </div>
              </div>
            </div>
          ))}
        </div>
        <dl className="kv" style={{ ...KV(72), rowGap: 10, margin: '14px 0 0', fontSize: 14, lineHeight: 1.5 }}>
          {CRITERIA.map(([k, v]) => (
            <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd>{v}</dd></div>
          ))}
        </dl>
        <details style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: 14 }}>근거</summary>
          <div style={{ marginTop: 8 }}>
            {BASIS.map(([k, v]) => (
              <p key={k} style={{ fontSize: 13.5, lineHeight: 1.55, margin: '0 0 8px' }}><b>{k}</b> · {v}</p>
            ))}
          </div>
        </details>
      </section>

      <h2 className="sub" style={{ margin: '18px 16px 0', fontSize: 14, fontWeight: 600 }}>트랙별 실험</h2>
      {TRACKS.map((t) => {
        const main = t.exps.filter((e) => e.status !== '탈락').sort((a, b) => (a.status === b.status ? 0 : a.status === '통과' ? -1 : 1)).slice(0, 3);
        return (
          <section className="card" key={t.name}>
            <h3 style={{ fontSize: 16, fontWeight: 600 }}>{t.name}</h3>
            <p className="sub" style={{ margin: '2px 0 0' }}>{t.line}</p>
            <dl className="kv" style={{ ...KV(64), rowGap: 8, margin: '10px 0 0', fontSize: 13.5, lineHeight: 1.5 }}>
              <div style={{ display: 'contents' }}><dt>입력</dt><dd>{t.input}</dd></div>
              <div style={{ display: 'contents' }}><dt>대상</dt><dd>{t.target}</dd></div>
              <div style={{ display: 'contents' }}><dt>재학습</dt><dd>{t.retrain}</dd></div>
            </dl>
            <div style={{ marginTop: 10, fontSize: 13.5, fontWeight: 500 }}>시도 {t.exps.length} · 유망 {count(t, '유망')} · 통과 {count(t, '통과')}</div>
            <div style={{ marginTop: 8 }}>
              {t.exps.length === 0
                ? <div className="sub">새 기준 실험 없음</div>
                : <div className="mx light">{t.exps.map((e) => <i key={e.name} className={CELL[e.status]} />)}</div>}
            </div>
            {main.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="sub" style={{ fontWeight: 600 }}>주요 실험</div>
                {main.map((e) => (
                  <div key={e.name} style={{ marginTop: 4 }}>
                    <div style={{ fontSize: 14, fontWeight: 500 }}>{e.name}</div>
                    <div className="sub" style={{ lineHeight: 1.5 }}>{e.note}</div>
                  </div>
                ))}
              </div>
            )}
            <div style={{ marginTop: 12 }}>
              <div className="sub" style={{ fontWeight: 600 }}>다음 실험</div>
              {t.next.map((n) => <div key={n} style={{ fontSize: 13.5, lineHeight: 1.5, marginTop: 2 }}>{n}</div>)}
            </div>
          </section>
        );
      })}

      <details className="card round">
        <summary>
          <div>
            <h2>지난 실험 보관함</h2>
            <div className="sub" style={{ marginTop: 2 }}>{ROUNDS[0].doc}까지 · 시도 {trials}회 · 기존 기준</div>
          </div>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <p className="sub" style={{ marginTop: 10, lineHeight: 1.55 }}>기존 기준(1년 구간 승률 55%·DSR 0.5)으로 평가한 기록. 삭제하지 않고 보관.</p>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>보류 {tally.count.보류} · 탈락 {tally.count.탈락}</div>
        <ul style={{ margin: '10px 0 0', padding: 0, listStyle: 'none', borderTop: '1px solid var(--line)' }}>
          {ROUNDS.map((r) => (
            <li key={r.round} className="row" style={{ fontSize: 13.5 }}>{r.title}</li>
          ))}
        </ul>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
