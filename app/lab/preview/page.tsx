import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면만 그린다. 아래 문구는 모두 고정 값이다(DB·네트워크·데이터 처리 없음).
type V = '통과' | '가능성' | '탈락';
type Exp = { name: string; v: V; note: string };
type Branch = { name: string; line: string; input: string; target: string; retrain: string; next: [string, string][]; exps: Exp[] };

const FLOW: [string, string][] = [
  ['찾기', '미국 1940년대~1999년 시작 구간, 50번 넘게'],
  ['확인', '미국 2000~2025년 시작 23번, 한국 2001년부터(원화로 바꾼 S&P와 비교)'],
  ['실시간 기록', '돈 안 넣고 실제 시장에서'],
];

const CRITERIA: [string, string][] = [
  ['목표', '언제 시작해도 S&P 500을 쭉 들고 있는 것보다 더 벌기'],
  ['비교 대상', '구간 첫날 S&P 500을 사서 끝까지 보유(배당 재투자)'],
  ['구간', '3년, 시작일을 1년씩 밀며 여러 번'],
  ['판정', '구간 평균 수익이 S&P보다 높으면 후보, 이긴 횟수는 참고로만'],
  ['재학습', '1년에 한 번, 학습 자료 전부·최근 10년·최근 5년 세 판 비교'],
  ['손절', '산 뒤 S&P보다 10%p 넘게 더 빠지면 로직이 고르는 다른 것(S&P 포함)으로 갈아타기'],
  ['비용', '거래 비용만, 연금저축·ISA라 세금은 판정에서 뺌'],
  ['실제 매수', '국내 상장 ETF와 한국 주식'],
];

const BASIS: [string, string][] = [
  ['새 기준', '옛 기준은 시도 678번에도 통과가 거의 없었고 1년마다 재학습하는 운영과 맞지 않았음'],
  ['3년 구간', '호황과 불황이 한 번쯤 들어가는 길이'],
  ['1년씩 밀기', '확인 구간만 23번 잴 수 있음, 겹치지 않게 재면 8번뿐이라 운이 크게 섞임'],
  ['낙폭', '1963~2024 미국에서 덜 흔들린 20%는 연 11.2%, 제일 흔들린 20%는 연 5.6%, 크게 흔들린다고 더 벌지 않음'],
  ['손절 방식', '고정 10% 손절은 짝 비교에서 수익이 줄어 안 씀, 대신 S&P 대비 10%p'],
  ['세금 제외', '연금저축·ISA는 팔 때마다 세금이 붙지 않음'],
];

const BRANCHES: Branch[] = [
  {
    name: '규칙으로 사고팔기',
    line: '사람이 정한 점수 규칙으로 묶음을 고름',
    input: '오름세·추세, 싼 정도, 금리·수출 같은 경기 지표',
    target: '미국 업종·스타일 묶음 6~10개 중 상위 2~3개',
    retrain: '규칙은 그대로, 조절값만 미리 정한 후보 중 1년마다 다시 고름',
    next: [
      ['추세만 + S&P 대비 손절', '가장 단순한 비교판'],
      ['A1 새 기준 재측정', '3년 구간 평균으로 다시 잼'],
    ],
    exps: [{ name: 'A1 가치·오름세·추세 점수(V1)', v: '가능성', note: '21차에서 옮겨 옴. 옛 기준 발견·확인 통과, 새 기준 재측정 전' }],
  },
  {
    name: '머신러닝',
    line: '지표 여러 개로 다음 3개월에 나을 묶음 순서를 학습',
    input: '묶음별 지표 20~40개(여러 기간 오름세, 흔들림, 싼 정도, 금리·환율)',
    target: '다음 3개월 S&P보다 나을 순서대로 상위 2~3개',
    retrain: '1년에 한 번, 학습 자료 세 판 비교',
    next: [
      ['업종 묶음 순위 매기기(나무 모형)', '그래디언트 부스팅으로 순위만 예측'],
      ['같은 자료로 단순 회귀', '나무 모형이 이걸 못 이기면 버림'],
    ],
    exps: [],
  },
  {
    name: '딥러닝',
    line: '가격·지표의 흐름을 그대로 넣어 비중을 정함',
    input: '묶음별 가격·지표의 최근 1~3년 흐름',
    target: '묶음 비중(합 100%)',
    retrain: '1년에 한 번, 시작값을 5번 바꿔 돌린 평균으로 판정',
    next: [
      ['작은 시계열 신경망(LSTM)', '비중을 직접 학습'],
      ['머신러닝 첫 실험과 맞대기', '자료가 적어 머신러닝보다 나을 때만 남김'],
    ],
    exps: [],
  },
  {
    name: '그 외',
    line: '뉴스·공시 점수, 여러 갈래 후보 섞기',
    input: '뉴스·공시 점수, 다른 갈래 후보의 신호',
    target: '한국 업종·종목, 또는 갈래를 섞은 비중',
    retrain: '뉴스는 과거 자료가 짧아 찾기 대신 실시간 기록부터',
    next: [
      ['뉴스 점수로 한국 업종 기울이기', '돈 안 넣고 실시간 기록으로 시작'],
      ['세 갈래 후보 반씩 섞기', '갈래마다 후보가 생긴 뒤에'],
    ],
    exps: [],
  },
];

const CLS: Record<V, string> = { 통과: 'cand', 가능성: 'hold', 탈락: '' };
const TAG: Record<V, string> = { 통과: 'ok', 가능성: 'warn', 탈락: '' };
const count = (b: Branch, v: V) => b.exps.filter((e) => e.v === v).length;
const sum = (v: V | null) => BRANCHES.reduce((n, b) => n + (v ? count(b, v) : b.exps.length), 0);

export default function LabPreviewPage() {
  const t = labTally();
  const notable = (b: Branch) =>
    [...b.exps.filter((e) => e.v === '통과'), ...b.exps.filter((e) => e.v === '가능성')].slice(0, 3);
  return (
    <main className="page">
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>언제 시작해도 S&amp;P 500 보유보다 더 버는 방법을 찾아요.</p>
      </div>

      <section className="card dark">
        <p className="lead" style={{ fontSize: 17, fontWeight: 600, lineHeight: 1.45, letterSpacing: '-0.01em' }}>
          새 기준 시도 {sum(null)}번, 가능성 {sum('가능성')}개, 통과 {sum('통과')}개
        </p>
        <div style={{ marginTop: 10 }}>
          <div className="sub" style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 40px 52px 40px', gap: 6, textAlign: 'right' }}>
            <span style={{ textAlign: 'left' }}>갈래</span><span>시도</span><span>가능성</span><span>통과</span>
          </div>
          {BRANCHES.map((b) => (
            <div key={b.name} style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 40px 52px 40px', gap: 6, textAlign: 'right', padding: '8px 0', borderTop: '1px solid var(--dark-line)', fontSize: 14 }}>
              <span style={{ textAlign: 'left' }}>{b.name}</span>
              <span>{b.exps.length}</span><span>{count(b, '가능성')}</span><span>{count(b, '통과')}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="card">
        <h2>검증 기준</h2>
        <div style={{ display: 'flex', alignItems: 'stretch', gap: 4, marginTop: 10 }}>
          {FLOW.flatMap(([k, d], i) => [
            i > 0 ? <span key={`s${i}`} className="sub" aria-hidden="true" style={{ alignSelf: 'center' }}>›</span> : null,
            <div key={k} style={{ flex: 1, minWidth: 0, border: '1px solid var(--line)', borderRadius: 10, padding: '8px 8px' }}>
              <div style={{ fontSize: 13, fontWeight: 600 }}>{k}</div>
              <div className="sub" style={{ marginTop: 2, fontSize: 12, lineHeight: 1.45 }}>{d}</div>
            </div>,
          ])}
        </div>
        <dl className="kv" style={{ marginTop: 14, marginBottom: 0 }}>
          {CRITERIA.flatMap(([k, d]) => [<dt key={`t${k}`}>{k}</dt>, <dd key={`d${k}`} style={{ fontSize: 14, lineHeight: 1.5 }}>{d}</dd>])}
        </dl>
      </section>

      <details className="card round" open>
        <summary>
          <h2>근거</h2>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <div style={{ marginTop: 6 }}>
          {BASIS.map(([k, d]) => (
            <div key={k} className="row" style={{ display: 'block' }}>
              <div style={{ fontSize: 14, fontWeight: 600 }}>{k}</div>
              <div className="sub" style={{ marginTop: 2, lineHeight: 1.55 }}>{d}</div>
            </div>
          ))}
        </div>
      </details>

      <h2 style={{ margin: '20px 16px 0', fontSize: 14, fontWeight: 600 }}>갈래별 실험</h2>
      {BRANCHES.map((b) => (
        <section key={b.name} className="card">
          <h2>{b.name}</h2>
          <p className="sub" style={{ margin: '4px 0 0' }}>{b.line}</p>
          <dl className="kv" style={{ marginTop: 10, marginBottom: 0 }}>
            <dt>입력</dt><dd style={{ fontSize: 14 }}>{b.input}</dd>
            <dt>선택 대상</dt><dd style={{ fontSize: 14 }}>{b.target}</dd>
            <dt>재학습</dt><dd style={{ fontSize: 14 }}>{b.retrain}</dd>
          </dl>
          <div style={{ marginTop: 12, fontSize: 13, fontWeight: 600 }}>
            시도 {b.exps.length} · 가능성 {count(b, '가능성')} · 통과 {count(b, '통과')}
          </div>
          <div style={{ marginTop: 8 }}>
            {b.exps.length === 0 ? (
              <div className="sub">아직 새 기준으로 잰 실험이 없어요</div>
            ) : (
              <div className="mx light" role="img" aria-label={`실험 ${b.exps.length}개`}>
                {b.exps.map((e) => <i key={e.name} className={CLS[e.v]} />)}
              </div>
            )}
          </div>
          {notable(b).length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div className="sub" style={{ fontWeight: 600 }}>눈에 띄는 실험</div>
              {notable(b).map((e) => (
                <div key={e.name} className="row" style={{ display: 'block' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <span style={{ fontSize: 14, fontWeight: 500 }}>{e.name}</span>
                    <span className={`tag ${TAG[e.v]}`} style={{ flex: 'none' }}>{e.v}</span>
                  </div>
                  <div className="sub" style={{ marginTop: 4, lineHeight: 1.55 }}>{e.note}</div>
                </div>
              ))}
            </div>
          )}
          <div style={{ marginTop: 12 }}>
            <div className="sub" style={{ fontWeight: 600 }}>다음 실험</div>
            {b.next.map(([k, d]) => (
              <div key={k} style={{ marginTop: 6, fontSize: 14, lineHeight: 1.5 }}>
                {k}<span className="sub">: {d}</span>
              </div>
            ))}
          </div>
        </section>
      ))}

      <details className="card round">
        <summary>
          <div>
            <h2>지난 실험 보관함</h2>
            <div className="sub" style={{ marginTop: 2 }}>{ROUNDS[0].doc}까지 · 시도 {labTrials()}번 · 옛 기준으로 잰 기록</div>
          </div>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <p className="sub" style={{ marginTop: 10, lineHeight: 1.55 }}>옛 기준(1년 구간 55% 이상 이기기, DSR 0.5 이상)으로 잰 기록. 지우지 않고 보관.</p>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>보류 {t.count.보류} · 탈락 {t.count.탈락}</div>
        <ul style={{ margin: '10px 0 0', paddingLeft: 18, fontSize: 13, lineHeight: 1.6 }}>
          {ROUNDS.map((r) => <li key={r.round}>{r.title}</li>)}
        </ul>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
