import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면에 보이는 글은 모두 이 파일 안의 고정 글이다.
type Status = '통과' | '유망' | '탈락';
type Exp = { name: string; status: Status; note: string };
type Track = { name: string; line: string; input: string; target: string; retrain: string; next: [string, string]; exps: Exp[] };

const CELL: Record<Status, string> = { 통과: 'cand', 유망: 'hold', 탈락: '' };

const TRACKS: Track[] = [
  {
    name: '룰 기반',
    line: '사전에 정한 점수 규칙으로 자산군 선택',
    input: '모멘텀·추세, 밸류에이션(BE/ME), 금리·수출 등 매크로',
    target: '미국 섹터·스타일 6~10개 중 상위 2~3개',
    retrain: '규칙 고정, 파라미터만 사전 후보 중 연 1회 재선택',
    next: ['추세 + 상대 손절: 최소 비교 기준(baseline)', 'A1 재측정: 3년 롤링 평균으로 재평가'],
    exps: [{ name: 'A1 밸류·모멘텀·추세 결합 (V1)', status: '유망', note: '21차 이관 · 기존 기준 탐색·검증 통과 · 새 기준 재측정 전' }],
  },
  {
    name: '머신러닝',
    line: '다중 팩터로 향후 3개월 상대 성과 순위 예측',
    input: '자산군별 팩터 20~40개(기간별 모멘텀, 변동성, 밸류에이션, 금리·환율)',
    target: '3개월 기대 초과수익 상위 2~3개',
    retrain: '연 1회, 학습 윈도 3종 비교',
    next: ['섹터 순위 예측 (Gradient Boosting): 순위만 예측', '선형 회귀 기준선: GBM이 못 넘으면 폐기'],
    exps: [],
  },
  {
    name: '딥러닝',
    line: '시계열 원자료로 비중 직접 학습',
    input: '자산군별 가격·지표 최근 1~3년 시계열',
    target: '자산군 비중 (합 100%)',
    retrain: '연 1회, 시드 5개 평균으로 판정',
    next: ['소형 시계열 모델 (LSTM): 비중 직접 학습', '머신러닝 대비 비교: 데이터가 적어 ML을 넘을 때만 유지'],
    exps: [],
  },
  {
    name: '그 외',
    line: '뉴스·공시 점수와 트랙 간 결합',
    input: '뉴스·공시 감성 점수, 타 트랙 신호',
    target: '국내 섹터·종목, 또는 트랙 결합 비중',
    retrain: '뉴스는 과거 데이터가 짧아 탐색 생략, 실전 검증부터',
    next: ['뉴스 점수 기반 국내 섹터 틸트: 무주문 실시간 기록으로 시작', '트랙 앙상블 (동일 비중): 트랙별 유망 후보 확보 후'],
    exps: [],
  },
];

const FLOW: { title: string; en: string; desc: React.ReactNode }[] = [
  { title: '탐색', en: 'In-sample', desc: <>미국 <span style={{ whiteSpace: 'nowrap' }}>1940~1999</span> 시작, 3년 롤링 <span style={{ whiteSpace: 'nowrap' }}>50+구간</span></> },
  { title: '검증', en: 'Out-of-sample', desc: <>미국 <span style={{ whiteSpace: 'nowrap' }}>2000~2025</span> <span style={{ whiteSpace: 'nowrap' }}>23구간</span> + 한국 <span style={{ whiteSpace: 'nowrap' }}>2001~</span> (원화 S&amp;P 대비)</> },
  { title: '실전 검증', en: 'Paper trading', desc: '무주문 실시간 기록' },
];

const RULES: [string, string][] = [
  ['목표', '모든 진입 시점에서 S&P 500 Buy & Hold 대비 초과수익'],
  ['벤치마크', 'S&P 500 Buy & Hold (배당 재투자)'],
  ['평가 구간', '3년 롤링, 1년 간격'],
  ['통과 조건', '구간 평균 수익률 > 벤치마크 (승률은 참고)'],
  ['재학습', '연 1회 · 학습 윈도 전체·10년·5년 비교'],
  ['손절', '진입 후 벤치마크 대비 −10%p 이탈 시 교체 (S&P 500 포함)'],
  ['비용', '거래비용 반영, 세금 제외 (연금저축·ISA)'],
  ['투자 대상', '국내 상장 ETF · 국내 주식'],
];

const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 롤링', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 비중첩 분할은 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
  ['세금 제외', '연금저축·ISA는 매매마다 과세되지 않음'],
];

const count = (t: Track, s: Status) => t.exps.filter((e) => e.status === s).length;
const th: React.CSSProperties = { textAlign: 'right', fontWeight: 400, fontSize: 12.5, padding: '6px 0', color: 'var(--dark-sub)' };
const td: React.CSSProperties = { textAlign: 'right', padding: '8px 0', borderTop: '1px solid var(--dark-line)', fontVariantNumeric: 'tabular-nums' };

export default function LabPreviewPage() {
  const t = labTally();
  const tot = { tries: TRACKS.reduce((a, x) => a + x.exps.length, 0), hold: TRACKS.reduce((a, x) => a + count(x, '유망'), 0), pass: TRACKS.reduce((a, x) => a + count(x, '통과'), 0) };
  return (
    <main className="page">
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>모든 진입 시점에서 S&amp;P 500 Buy &amp; Hold를 넘는 전략 탐색</p>
      </div>

      <section className="card dark">
        <h2 style={{ fontSize: 16 }}>트랙별 현황</h2>
        <table style={{ width: '100%', marginTop: 8, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr><th style={{ ...th, textAlign: 'left' }}>트랙</th><th style={th}>시도</th><th style={th}>유망</th><th style={th}>통과</th></tr>
          </thead>
          <tbody>
            {TRACKS.map((x) => (
              <tr key={x.name}>
                <td style={{ ...td, textAlign: 'left' }}>{x.name}</td>
                <td style={td}>{x.exps.length}</td><td style={td}>{count(x, '유망')}</td><td style={td}>{count(x, '통과')}</td>
              </tr>
            ))}
            <tr>
              <td style={{ ...td, textAlign: 'left', fontWeight: 600 }}>합계</td>
              <td style={{ ...td, fontWeight: 600 }}>{tot.tries}</td><td style={{ ...td, fontWeight: 600 }}>{tot.hold}</td><td style={{ ...td, fontWeight: 600 }}>{tot.pass}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2 style={{ fontSize: 16 }}>검증 기준</h2>
        <div style={{ display: 'flex', alignItems: 'stretch', gap: 4, marginTop: 10 }}>
          {FLOW.map((f, i) => (
            <div key={f.title} style={{ display: 'contents' }}>
              {i > 0 && <span aria-hidden="true" style={{ alignSelf: 'center', color: 'var(--sub)' }}>›</span>}
              <div style={{ flex: 1, minWidth: 0, border: '1px solid var(--line)', borderRadius: 8, padding: '8px 8px' }}>
                <div style={{ fontWeight: 700, fontSize: 14 }}>{f.title}</div>
                <div style={{ fontSize: 11, color: 'var(--sub)' }}>{f.en}</div>
                <div style={{ fontSize: 12, lineHeight: 1.5, marginTop: 4 }}>{f.desc}</div>
              </div>
            </div>
          ))}
        </div>
        <dl className="kv" style={{ marginTop: 14, fontSize: 14 }}>
          {RULES.map(([k, v]) => (<div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd>{v}</dd></div>))}
        </dl>
        <details style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontWeight: 600, fontSize: 14 }}>근거</summary>
          <div style={{ marginTop: 8 }}>
            {BASIS.map(([k, v]) => (
              <p key={k} style={{ margin: '0 0 8px', fontSize: 13, lineHeight: 1.55 }}><b>{k}</b> {v}</p>
            ))}
          </div>
        </details>
      </section>

      <div className="sub" style={{ margin: '20px 16px 0', fontWeight: 600 }}>트랙별 실험</div>
      {TRACKS.map((x) => {
        const main = x.exps.filter((e) => e.status !== '탈락').sort((a, b) => (a.status === b.status ? 0 : a.status === '통과' ? -1 : 1)).slice(0, 3);
        return (
          <section className="card" key={x.name}>
            <h2 style={{ fontSize: 16 }}>{x.name}</h2>
            <p className="sub" style={{ margin: '2px 0 10px' }}>{x.line}</p>
            <dl className="kv" style={{ fontSize: 14 }}>
              <dt>입력</dt><dd>{x.input}</dd>
              <dt>대상</dt><dd>{x.target}</dd>
              <dt>재학습</dt><dd>{x.retrain}</dd>
            </dl>
            <div className="sub" style={{ marginTop: 12 }}>시도 {x.exps.length} · 유망 {count(x, '유망')} · 통과 {count(x, '통과')}</div>
            <div style={{ marginTop: 8 }}>
              {x.exps.length === 0
                ? <div className="muted">새 기준 실험 없음</div>
                : <div className="mx light">{x.exps.map((e) => <i key={e.name} className={CELL[e.status]} />)}</div>}
            </div>
            {main.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div style={{ fontSize: 13, fontWeight: 600 }}>주요 실험</div>
                {main.map((e) => (
                  <div key={e.name} style={{ marginTop: 6 }}>
                    <div style={{ fontSize: 14 }}>{e.name}</div>
                    <div className="muted">{e.note}</div>
                  </div>
                ))}
              </div>
            )}
            <div style={{ marginTop: 12 }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>다음 실험</div>
              {x.next.map((n) => <div key={n} style={{ fontSize: 13, lineHeight: 1.55, marginTop: 4 }}>{n}</div>)}
            </div>
          </section>
        );
      })}

      <details className="card round">
        <summary>
          <div>
            <h2>지난 실험 보관함</h2>
            <div className="sub" style={{ marginTop: 2 }}>{ROUNDS[0].doc}까지 · 시도 {labTrials()}회 · 기존 기준</div>
          </div>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <p style={{ marginTop: 10, fontSize: 14, lineHeight: 1.6 }}>기존 기준(1년 구간 승률 55%·DSR 0.5)으로 평가한 기록. 삭제하지 않고 보관.</p>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>보류 {t.count.보류} · 탈락 {t.count.탈락}</div>
        <ul style={{ margin: '10px 0 0', padding: '0 0 0 18px', fontSize: 13, lineHeight: 1.6 }}>
          {ROUNDS.map((r) => <li key={r.round}>{r.title}</li>)}
        </ul>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
