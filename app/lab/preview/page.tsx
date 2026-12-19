import type { ReactNode } from 'react';
import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면에 보일 문구는 모두 이 파일 안 고정 글. 데이터·계산 연결 없음.

type Status = '통과' | '유망' | '탈락';
type Exp = { name: string; status: Status; note: string };
type Track = { name: string; line: string; input: string; target: string; retrain: string; next: [string, string]; exps: Exp[] };

const CELL: Record<Status, string> = { 통과: 'cand', 유망: 'hold', 탈락: '' };
const LABEL_W = 68;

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

const nb = (s: string) => <span style={{ whiteSpace: 'nowrap' }}>{s}</span>;

const FLOW: { name: string; en: string; desc: string; lines: ReactNode[] }[] = [
  { name: '탐색', en: 'In-sample', desc: '학습 구간 전략 개발', lines: [<>(학습 구간: 미국 {nb('~1999')})</>] },
  { name: '검증', en: 'Out-of-sample', desc: 'OOS 성과 검증', lines: [<>(검증 구간: 미국 {nb('2000~2025')}</>, <>→ 한국 {nb('2001~')})</>] },
  { name: '실전 검증', en: 'Paper trading', desc: '실시간 모의매매', lines: [<>(실제 매수 조건 동일 적용)</>] },
];

const CRITERIA: [string, ReactNode[]][] = [
  ['목표', ['어느 시점에 시작해도', <>{nb('S&P 500')} {nb('Buy & Hold')} 대비 초과수익</>]],
  ['벤치마크', [<>{nb('S&P 500')} {nb('Buy & Hold')}</>, '(배당 재투자, 세후·비용 차감)']],
  ['평가 방식', ['3년 보유 성과', '시작 시점 1년씩 이동하며 반복 측정']],
  ['통과 조건', ['전체 평균 세후 수익률 > 벤치마크', '(승률은 참고 지표)']],
  ['재학습', ['연 1회, 학습 기간 3종 비교', '(전체·최근 10년·최근 5년)']],
  ['손절', [<>벤치마크 대비 {nb('−10%p')} 이탈 시 교체</>, <>({nb('S&P 500')} 포함)</>]],
  ['투자 대상', ['국내 주식·국내 ETF', '미국 주식·미국 ETF, 시점별 선택']],
  ['계좌', ['국내 자산: 연금저축·ISA', '미국 자산: 해외주식 계좌']],
  ['비용·세금', ['매매 수수료·환전 비용·계좌별 세금 전부 반영', '(해외 양도세 22%, 미국 배당 원천징수 15% 등)']],
];

const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 롤링', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 비중첩 분할은 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
];

const kvStyle = { gridTemplateColumns: `${LABEL_W}px minmax(0,1fr)` } as const;

function count(t: Track) {
  return { tries: t.exps.length, hold: t.exps.filter((e) => e.status === '유망').length, pass: t.exps.filter((e) => e.status === '통과').length };
}

export default function LabPreviewPage() {
  const t = labTally();
  const trials = labTrials();
  const rows = TRACKS.map((tr) => ({ name: tr.name, ...count(tr) }));
  const sum = rows.reduce((a, r) => ({ tries: a.tries + r.tries, hold: a.hold + r.hold, pass: a.pass + r.pass }), { tries: 0, hold: 0, pass: 0 });
  const th = { fontSize: 12, fontWeight: 400, color: 'var(--dark-sub)', padding: '0 0 6px', textAlign: 'right' as const };
  const td = { padding: '8px 0', textAlign: 'right' as const, borderTop: '1px solid var(--dark-line)', fontVariantNumeric: 'tabular-nums' as const };

  return (
    <main className="page" style={{ wordBreak: 'keep-all' }}>
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>모든 진입 시점에서 S&amp;P 500 Buy &amp; Hold를 넘는 전략 탐색</p>
      </div>

      <section className="card dark">
        <h2>트랙별 현황</h2>
        <table style={{ width: '100%', marginTop: 10, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr>
              <th style={{ ...th, textAlign: 'left' }}>트랙</th><th style={th}>시도</th><th style={th}>유망</th><th style={th}>통과</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name}>
                <td style={{ ...td, textAlign: 'left' }}>{r.name}</td><td style={td}>{r.tries}</td><td style={td}>{r.hold}</td><td style={td}>{r.pass}</td>
              </tr>
            ))}
            <tr>
              <td style={{ ...td, textAlign: 'left', fontWeight: 600 }}>합계</td>
              <td style={{ ...td, fontWeight: 600 }}>{sum.tries}</td><td style={{ ...td, fontWeight: 600 }}>{sum.hold}</td><td style={{ ...td, fontWeight: 600 }}>{sum.pass}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>검증 기준</h2>
        <div style={{ marginTop: 12 }}>
          {FLOW.map((s, i) => (
            <div key={s.name}>
              {i > 0 && <div aria-hidden="true" style={{ color: 'var(--mute)', fontSize: 14, lineHeight: 1.2, padding: '2px 0 2px 2px' }}>↓</div>}
              <div style={{ border: '1px solid var(--line)', borderRadius: 10, padding: '9px 12px' }}>
                <div>
                  <span style={{ fontSize: 14, fontWeight: 700 }}>{s.name}</span>{' '}
                  <span className="muted">{s.en}</span>
                </div>
                <div style={{ fontSize: 13.5, marginTop: 2, whiteSpace: 'nowrap' }}>{s.desc}</div>
                {s.lines.map((l, j) => <div key={j} className="muted" style={{ marginTop: j ? 0 : 2 }}>{l}</div>)}
              </div>
            </div>
          ))}
        </div>
        <dl className="kv" style={{ ...kvStyle, margin: '14px 0 0' }}>
          {CRITERIA.map(([k, lines]) => (
            <div key={k} style={{ display: 'contents' }}>
              <dt>{k}</dt>
              <dd style={{ fontSize: 13.5, lineHeight: 1.5 }}>
                {lines.map((l, i) => <div key={i} style={i ? { color: 'var(--sub)', fontSize: 12.5 } : undefined}>{l}</div>)}
              </dd>
            </div>
          ))}
        </dl>
        <details style={{ marginTop: 14, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontSize: 14, fontWeight: 600 }}>근거</summary>
          <div style={{ marginTop: 6 }}>
            {BASIS.map(([k, v]) => (
              <div key={k} className="row" style={{ display: 'block' }}>
                <div style={{ fontSize: 13.5, fontWeight: 700 }}>{k}</div>
                <div className="sub" style={{ marginTop: 2, lineHeight: 1.55 }}>{v}</div>
              </div>
            ))}
          </div>
        </details>
      </section>

      <div className="sub" style={{ margin: '20px 16px 0', fontWeight: 600 }}>트랙별 실험</div>
      {TRACKS.map((tr) => {
        const c = count(tr);
        const main = tr.exps.filter((e) => e.status !== '탈락').sort((a, b) => (a.status === b.status ? 0 : a.status === '통과' ? -1 : 1)).slice(0, 3);
        return (
          <section key={tr.name} className="card">
            <h2>{tr.name}</h2>
            <p className="sub" style={{ margin: '3px 0 0' }}>{tr.line}</p>
            <dl className="kv" style={{ ...kvStyle, margin: '12px 0 0' }}>
              <dt>입력</dt><dd style={{ fontSize: 13.5, lineHeight: 1.5 }}>{tr.input}</dd>
              <dt>대상</dt><dd style={{ fontSize: 13.5, lineHeight: 1.5 }}>{tr.target}</dd>
              <dt>재학습</dt><dd style={{ fontSize: 13.5, lineHeight: 1.5 }}>{tr.retrain}</dd>
            </dl>
            <div style={{ marginTop: 12, fontSize: 13, fontWeight: 600 }}>시도 {c.tries} · 유망 {c.hold} · 통과 {c.pass}</div>
            <div style={{ marginTop: 8 }}>
              {tr.exps.length === 0
                ? <div className="muted">새 기준 실험 없음</div>
                : <div className="mx light" role="img" aria-label={`실험 ${tr.exps.length}개`}>{tr.exps.map((e) => <i key={e.name} className={CELL[e.status]} />)}</div>}
            </div>
            {main.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <div className="muted" style={{ marginBottom: 2 }}>주요 실험</div>
                {main.map((e) => (
                  <div key={e.name} style={{ padding: '6px 0' }}>
                    <div style={{ fontSize: 13.5, fontWeight: 600 }}>{e.name} <span className={`tag ${e.status === '통과' ? 'ok' : 'warn'}`}>{e.status}</span></div>
                    <div className="sub" style={{ marginTop: 2, lineHeight: 1.5 }}>{e.note}</div>
                  </div>
                ))}
              </div>
            )}
            <div style={{ marginTop: 12, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
              <div className="muted" style={{ marginBottom: 4 }}>다음 실험</div>
              {tr.next.map((n) => <div key={n} style={{ fontSize: 13, lineHeight: 1.5, padding: '2px 0' }}>{n}</div>)}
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
        <p style={{ marginTop: 10, fontSize: 13.5, lineHeight: 1.6 }}>기존 기준(1년 구간 승률 55%·DSR 0.5)으로 평가한 기록. 삭제하지 않고 보관.</p>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 10 }}>보류 {t.count.보류} · 탈락 {t.count.탈락}</div>
        <div style={{ marginTop: 8, borderTop: '1px solid var(--line)' }}>
          {ROUNDS.map((r) => <div key={r.round} className="row" style={{ fontSize: 13 }}>{r.title}</div>)}
        </div>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
