import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면에 보이는 글은 모두 이 파일 안 고정 글이다.
type Status = '통과' | '유망' | '탈락';
type Exp = { name: string; status: Status; note: string };
type Track = { name: string; line: string; input: string; target: string; retrain: string; next: [string, string]; exps: Exp[] };

const CELL: Record<Status, string> = { 통과: 'cand', 유망: 'hold', 탈락: '' };

const FLOW: { name: string; en: string; desc: string; span: string }[] = [
  { name: '탐색', en: 'In-sample', desc: '학습 구간 전략 개발', span: '학습 구간: 미국 ~1999' },
  { name: '검증', en: 'Out-of-sample', desc: 'OOS 성과 검증', span: '검증 구간: 미국 2000~2025 → 한국 2001~' },
  { name: '실전 검증', en: 'Paper trading', desc: '실시간 모의매매', span: '실제 매수 조건 동일 적용' },
];

const CRITERIA: [string, string][] = [
  ['목표', '어느 시점에 시작해도 S&P 500 Buy & Hold 대비 초과수익'],
  ['벤치마크', 'S&P 500 Buy & Hold (배당 재투자, 세후·비용 차감)'],
  ['평가 방식', '3년 보유 성과, 시작 시점 1년씩 이동하며 반복 측정'],
  ['통과 조건', '전체 평균 세후 수익률 > 벤치마크 (승률은 참고 지표)'],
  ['재학습', '연 1회, 학습 기간 3종 비교 (전체·최근 10년·최근 5년)'],
  ['손절', '벤치마크 대비 −10%p 이탈 시 교체 (S&P 500 포함)'],
  ['투자 대상', '국내 주식·국내 ETF·미국 주식·미국 ETF, 시점별 선택'],
  ['계좌', '국내 자산 연금저축·ISA, 미국 자산 해외주식 계좌'],
  ['비용·세금', '매매 수수료·환전 비용·계좌별 세금 전부 반영 (해외 양도세 22%, 미국 배당 원천징수 15% 등)'],
];

const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 롤링', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 비중첩 분할은 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
];

const TRACKS: Track[] = [
  {
    name: '룰 기반', line: '사전에 정한 점수 규칙으로 자산군 선택',
    input: '모멘텀·추세, 밸류에이션(BE/ME), 금리·수출 등 매크로',
    target: '미국 섹터·스타일 6~10개 중 상위 2~3개',
    retrain: '규칙 고정, 파라미터만 사전 후보 중 연 1회 재선택',
    next: ['추세 + 상대 손절: 최소 비교 기준(baseline)', 'A1 재측정: 3년 롤링 평균으로 재평가'],
    exps: [{ name: 'A1 밸류·모멘텀·추세 결합 (V1)', status: '유망', note: '21차 이관 · 기존 기준 탐색·검증 통과 · 새 기준 재측정 전' }],
  },
  {
    name: '머신러닝', line: '다중 팩터로 향후 3개월 상대 성과 순위 예측',
    input: '자산군별 팩터 20~40개(기간별 모멘텀, 변동성, 밸류에이션, 금리·환율)',
    target: '3개월 기대 초과수익 상위 2~3개',
    retrain: '연 1회, 학습 윈도 3종 비교',
    next: ['섹터 순위 예측 (Gradient Boosting): 순위만 예측', '선형 회귀 기준선: GBM이 못 넘으면 폐기'],
    exps: [],
  },
  {
    name: '딥러닝', line: '시계열 원자료로 비중 직접 학습',
    input: '자산군별 가격·지표 최근 1~3년 시계열',
    target: '자산군 비중 (합 100%)',
    retrain: '연 1회, 시드 5개 평균으로 판정',
    next: ['소형 시계열 모델 (LSTM): 비중 직접 학습', '머신러닝 대비 비교: 데이터가 적어 ML을 넘을 때만 유지'],
    exps: [],
  },
  {
    name: '그 외', line: '뉴스·공시 점수와 트랙 간 결합',
    input: '뉴스·공시 감성 점수, 타 트랙 신호',
    target: '국내 섹터·종목, 또는 트랙 결합 비중',
    retrain: '뉴스는 과거 데이터가 짧아 탐색 생략, 실전 검증부터',
    next: ['뉴스 점수 기반 국내 섹터 틸트: 무주문 실시간 기록으로 시작', '트랙 앙상블 (동일 비중): 트랙별 유망 후보 확보 후'],
    exps: [],
  },
];

const count = (t: Track, s: Status) => t.exps.filter((e) => e.status === s).length;
const sum = (f: (t: Track) => number) => TRACKS.reduce((a, t) => a + f(t), 0);
const TAG: Record<Status, string> = { 통과: 'ok', 유망: 'warn', 탈락: '' };

const numCell: React.CSSProperties = { textAlign: 'right', fontVariantNumeric: 'tabular-nums', padding: '9px 0 9px 8px' };
const nameCell: React.CSSProperties = { textAlign: 'left', padding: '9px 8px 9px 0' };
const rule = '1px solid var(--dark-line)';

export default function LabPreviewPage() {
  const t = labTally();
  const trials = labTrials();
  return (
    <main className="page">
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>모든 진입 시점에서 S&amp;P 500 Buy &amp; Hold를 넘는 전략 탐색</p>
      </div>

      <section className="card dark">
        <h2>트랙별 현황</h2>
        <table style={{ width: '100%', marginTop: 8, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="sub">
              <th scope="col" style={{ ...nameCell, fontWeight: 400, borderBottom: rule }}>트랙</th>
              <th scope="col" style={{ ...numCell, fontWeight: 400, borderBottom: rule }}>시도</th>
              <th scope="col" style={{ ...numCell, fontWeight: 400, borderBottom: rule }}>유망</th>
              <th scope="col" style={{ ...numCell, fontWeight: 400, borderBottom: rule }}>통과</th>
            </tr>
          </thead>
          <tbody>
            {TRACKS.map((r) => (
              <tr key={r.name}>
                <th scope="row" style={{ ...nameCell, fontWeight: 400 }}>{r.name}</th>
                <td style={numCell}>{r.exps.length}</td>
                <td style={numCell}>{count(r, '유망')}</td>
                <td style={numCell}>{count(r, '통과')}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr style={{ fontWeight: 600 }}>
              <th scope="row" style={{ ...nameCell, fontWeight: 600, borderTop: rule }}>합계</th>
              <td style={{ ...numCell, borderTop: rule }}>{sum((r) => r.exps.length)}</td>
              <td style={{ ...numCell, borderTop: rule }}>{sum((r) => count(r, '유망'))}</td>
              <td style={{ ...numCell, borderTop: rule }}>{sum((r) => count(r, '통과'))}</td>
            </tr>
          </tfoot>
        </table>
      </section>

      <section className="card">
        <h2>검증 기준</h2>
        <div style={{ display: 'flex', alignItems: 'stretch', gap: 4, marginTop: 10 }}>
          {FLOW.map((f, i) => (
            <div key={f.name} style={{ display: 'contents' }}>
              {i > 0 && <span aria-hidden="true" className="sub" style={{ alignSelf: 'center' }}>›</span>}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 14, fontWeight: 600 }}>{f.name}</div>
                <div className="muted">{f.en}</div>
                <div style={{ fontSize: 13, marginTop: 4, lineHeight: 1.45 }}>{f.desc}</div>
                <div className="muted" style={{ marginTop: 2 }}>
                  ({f.span.split(/(~1999|2000~2025|2001~)/).map((p, k) => (/^(~1999|2000~2025|2001~)$/.test(p) ? <span key={k} style={{ whiteSpace: 'nowrap' }}>{p}</span> : p))})
                </div>
              </div>
            </div>
          ))}
        </div>
        <dl className="kv" style={{ margin: '14px 0 0', fontSize: 14, lineHeight: 1.5 }}>
          {CRITERIA.map(([k, v]) => (
            <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd>{v}</dd></div>
          ))}
        </dl>
        <details style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontSize: 14, fontWeight: 600 }}>근거</summary>
          <div style={{ marginTop: 8 }}>
            {BASIS.map(([k, v]) => (
              <div key={k} style={{ padding: '8px 0', fontSize: 13, lineHeight: 1.55 }}>
                <div style={{ fontWeight: 600 }}>{k}</div>
                <div>{v}</div>
              </div>
            ))}
          </div>
        </details>
      </section>

      <h2 className="sub" style={{ margin: '20px 16px 0', fontWeight: 600 }}>트랙별 실험</h2>
      {TRACKS.map((r) => {
        const main = [...r.exps.filter((e) => e.status === '통과'), ...r.exps.filter((e) => e.status === '유망')].slice(0, 3);
        return (
          <section className="card" key={r.name}>
            <h2>{r.name}</h2>
            <p className="sub" style={{ margin: '2px 0 0' }}>{r.line}</p>
            <dl className="kv" style={{ margin: '10px 0 0', fontSize: 14, lineHeight: 1.5 }}>
              <div style={{ display: 'contents' }}><dt>입력</dt><dd>{r.input}</dd></div>
              <div style={{ display: 'contents' }}><dt>대상</dt><dd>{r.target}</dd></div>
              <div style={{ display: 'contents' }}><dt>재학습</dt><dd>{r.retrain}</dd></div>
            </dl>
            <div style={{ marginTop: 12, fontSize: 13, fontWeight: 600 }}>시도 {r.exps.length} · 유망 {count(r, '유망')} · 통과 {count(r, '통과')}</div>
            <div style={{ marginTop: 8 }}>
              {r.exps.length === 0
                ? <div className="muted">새 기준 실험 없음</div>
                : <div className="mx light" role="img" aria-label={`실험 ${r.exps.length}개`}>{r.exps.map((e) => <i key={e.name} className={CELL[e.status]} />)}</div>}
            </div>
            {main.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="sub" style={{ fontWeight: 600 }}>주요 실험</div>
                {main.map((e) => (
                  <div className="row" key={e.name} style={{ display: 'block' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                      <span style={{ fontSize: 14, fontWeight: 500 }}>{e.name}</span>
                      <span className={`tag ${TAG[e.status]}`} style={{ flex: 'none' }}>{e.status}</span>
                    </div>
                    <div className="muted" style={{ marginTop: 3, lineHeight: 1.5 }}>{e.note}</div>
                  </div>
                ))}
              </div>
            )}
            <div style={{ marginTop: 12 }}>
              <div className="sub" style={{ fontWeight: 600 }}>다음 실험</div>
              {r.next.map((n) => <div key={n} style={{ fontSize: 13, lineHeight: 1.5, marginTop: 4 }}>{n}</div>)}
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
        <p style={{ marginTop: 10, fontSize: 13, lineHeight: 1.55 }}>기존 기준(1년 구간 승률 55%·DSR 0.5)으로 평가한 기록. 삭제하지 않고 보관.</p>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>보류 {t.count.보류} · 탈락 {t.count.탈락}</div>
        <ul style={{ margin: '10px 0 0', padding: 0, listStyle: 'none', borderTop: '1px solid var(--line)' }}>
          {ROUNDS.map((r) => <li key={r.round} className="row" style={{ fontSize: 13 }}>{r.title}</li>)}
        </ul>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
