import type { ReactNode } from 'react';
import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안: 화면 글은 모두 이 파일 안 고정 글이다.
const TRACKS: [string, number, number, number][] = [
  ['룰 기반', 1, 1, 0], ['머신러닝', 0, 0, 0], ['딥러닝', 0, 0, 0], ['그 외', 0, 0, 0],
];

const STEPS = [
  { n: 1, name: '탐색', en: 'In-sample', desc: '학습 구간 전략 개발', chips: ['학습 구간: 미국 ~1999'], tag: '유망', tagCls: 'warn', verdict: '학습 구간 성과 우수 · 숫자를 조금 바꿔도 유지' },
  { n: 2, name: '검증', en: 'Out-of-sample', desc: 'OOS 성과 검증', chips: ['미국 2000~2025', '→ 한국 2001~'], tag: '통과', tagCls: 'ok', verdict: 'OOS에서도 S&P 500 초과' },
  { n: 3, name: '실전 검증', en: 'Paper trading', desc: '실시간 모의매매', chips: ['실제 매수 조건 동일 적용'], tag: '', tagCls: '', verdict: '6개월 후 실제 투입' },
];

const CRITERIA: [string, string[]][] = [
  ['목표', ['어느 시점에 시작해도', 'S&P 500 Buy & Hold', '대비 초과수익']],
  ['벤치마크', ['S&P 500 Buy & Hold', '(배당 재투자, 세후·비용 차감)']],
  ['평가 방식', ['3년 보유 성과', '시작 시점 1년씩 이동하며', '반복 측정']],
  ['통과 조건', ['전체 평균 세후 수익률 > 벤치마크', '(승률은 참고 지표)']],
  ['재학습', ['연 1회, 학습 기간 3종 비교', '(전체·최근 10년·최근 5년)']],
  ['손절', ['벤치마크 대비 −10%p 이탈 시 교체', '(S&P 500 포함)']],
  ['방어 자산', ['고를 종목이 없을 때', 'S&P 500 보유']],
  ['투자 대상', ['국내 주식·국내 ETF', '미국 주식·미국 ETF', '시점별 선택']],
  ['계좌', ['국내 자산: 연금저축·ISA', '미국 자산: 해외주식 계좌']],
  ['비용·세금', ['매매 수수료·환전 비용', '계좌별 세금 전부 반영', '(해외 양도세 22%,', '미국 배당 원천징수 15% 등)']],
];

const BASIS: [string, string][] = [
  ['기준 전환', '기존 기준(1년 구간 승률 55%·DSR)은 678회 시도에도 통과가 거의 없었고, 연 1회 재학습 운영과 맞지 않음'],
  ['3년 구간', '상승·하락 국면이 한 번 이상 포함되는 길이'],
  ['1년 간격', '검증 23구간 확보, 겹치지 않게 나누면 8구간뿐이라 우연 영향이 큼'],
  ['변동성과 수익', '1963~2024 미국: 저변동 20% 연 11.2%, 고변동 20% 연 5.6%. 높은 변동성이 높은 수익으로 이어지지 않음'],
  ['손절 방식', '고정 −10% 손절은 짝 비교에서 수익 감소, 벤치마크 대비 −10%p 상대 손절 채택'],
];

const COMMON: [string, string[]][] = [
  ['매매 대상', ['그 시점에 실제로 살 수 있던 종목만', '거래량 적은 종목 제외']],
  ['체결', ['장 마감 자료로 계산', '다음 날 가격으로 체결']],
  ['교체', ['순위가 조금 바뀐 정도로는 유지', '(수수료·세금 절약)']],
  ['시작 순서', ['자료가 긴 ETF·지수부터', '개별 주식은 재무제표 확보 후']],
];

type Track = {
  name: string; desc: string; rows: [string, string[]][]; counts: [number, number, number];
  exp?: { name: string; note: string };
};
const TRACK_CARDS: Track[] = [
  {
    name: '① 룰 기반', desc: '검증된 투자 기준으로 점수 매겨 선택', counts: [1, 1, 0],
    rows: [
      ['점수 기준', ['최근 1년 상승세', '이익 대비 싼 정도', '회사 건전성', '덜 출렁임']],
      ['시장 하락 시', ['시장 전체가 내리막이면', 'S&P 500으로 피신']],
      ['채택 조건', ['조정하는 숫자 3개 이하', '숫자를 조금 바꿔도 성과 유지']],
    ],
    exp: { name: 'A1 밸류·모멘텀·추세 결합 (V1)', note: '21차 이관 · 기존 기준 탐색·검증 통과 · 새 기준 재측정 전' },
  },
  {
    name: '② 머신러닝', desc: '과거 정답으로 학습한 모델이 순위 예측', counts: [0, 0, 0],
    rows: [
      ['예측 대상(y)', ['다음 교체일까지 S&P보다', '더 오른 정도의 순위']],
      ['학습 방식', ['과거 매월 실제 순위를', '정답으로 학습']],
      ['입력(x)', ['가격 흐름', '재무제표(싼 정도·이익률·성장)', '금리·환율 등 시장 환경', '한국: 외국인·기관 매수']],
      ['채택 조건', ['단순 모델보다 나을 때만']],
    ],
  },
  {
    name: '③ 딥러닝', desc: '날짜별 가격 원자료까지 쓰는 신경망 모델', counts: [0, 0, 0],
    rows: [
      ['예측 대상(y)', ['머신러닝과 동일', '(같은 대상이어야 비교 가능)']],
      ['입력(x)', ['머신러닝 입력 전부', '+ 최근 1년 날짜별 가격 원자료']],
      ['채택 조건', ['머신러닝보다 나을 때만']],
    ],
  },
  {
    name: '④ 그 외', desc: '새로운 자료와 트랙 결합', counts: [0, 0, 0],
    rows: [
      ['입력', ['실적 발표 결과', '자사주 매입 공시', '뉴스 분위기']],
      ['트랙 결합', ['1~3번 트랙 점수를 합쳐 쓰는 방식 시험']],
    ],
  },
];

const NW = /(S&P 500|Buy & Hold|−10%p|2000~2025|~1999|2001~|22%|15%)/g;
/** 짧은 묶음만 줄바꿈 금지로 감싼다. */
function nw(s: string): ReactNode[] {
  return s.split(NW).map((p, i) => (i % 2 ? <span key={i} style={{ whiteSpace: 'nowrap' }}>{p}</span> : p));
}

const KV_ROW = { display: 'grid', gridTemplateColumns: '76px minmax(0,1fr)', columnGap: 10, padding: '9px 0', borderBottom: '1px solid var(--line)' } as const;

function Kv({ rows, last }: { rows: [string, string[]][]; last?: boolean }) {
  return (
    <div>
      {rows.map(([k, lines], i) => (
        <div key={k} style={{ ...KV_ROW, borderBottom: last && i === rows.length - 1 ? 0 : KV_ROW.borderBottom }}>
          <div className="sub" style={{ whiteSpace: 'nowrap' }}>{k}</div>
          <div style={{ fontSize: 14, lineHeight: 1.5, textAlign: 'left' }}>
            {lines.map((l) => <div key={l}>{nw(l)}</div>)}
          </div>
        </div>
      ))}
    </div>
  );
}

const CIRCLE = { width: 28, height: 28, borderRadius: 14, background: 'var(--ink)', color: '#fff', fontSize: 14, fontWeight: 600, display: 'flex', alignItems: 'center', justifyContent: 'center', flex: 'none' } as const;
const PILL = { display: 'inline-block', maxWidth: '100%', fontSize: 12, lineHeight: 1.4, padding: '3px 10px', borderRadius: 12, background: '#EDEEE9', color: 'var(--sub)' } as const;

function Timeline() {
  return (
    <div style={{ marginTop: 14 }}>
      {STEPS.map((s, i) => (
        <div key={s.n} style={{ display: 'grid', gridTemplateColumns: '28px minmax(0,1fr)', columnGap: 12 }}>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
            <div style={CIRCLE}>{s.n}</div>
            {i < STEPS.length - 1 && (
              <div style={{ flex: 1, width: 2, background: 'var(--line)', margin: '4px 0', minHeight: 24, position: 'relative' }}>
                <span aria-hidden="true" style={{ position: 'absolute', top: '50%', left: '50%', transform: 'translate(-50%,-50%)', background: 'var(--card)', color: 'var(--sub)', fontSize: 13, lineHeight: 1, padding: '2px 0' }}>↓</span>
              </div>
            )}
          </div>
          <div style={{ paddingBottom: i < STEPS.length - 1 ? 16 : 0 }}>
            <div style={{ lineHeight: 28 + 'px' }}>
              <span style={{ fontSize: 17, fontWeight: 700 }}>{s.name}</span>{' '}
              <span className="muted">{s.en}</span>
            </div>
            <div className="sub" style={{ marginTop: 2 }}>{s.desc}</div>
            <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
              {s.chips.map((c) => <span key={c} style={PILL}>{nw(c)}</span>)}
            </div>
            <div style={{ marginTop: 8, display: 'flex', alignItems: 'flex-start', gap: 8 }}>
              {s.tag
                ? <><span className={`tag ${s.tagCls}`} style={{ flex: 'none', marginTop: 1 }}>{s.tag}</span><span style={{ fontSize: 13, lineHeight: 1.5 }}>{nw(s.verdict)}</span></>
                : <span style={{ fontSize: 14, fontWeight: 700, lineHeight: 1.5 }}>{s.verdict}</span>}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export default function LabPreviewPage() {
  const t = labTally();
  const trials = labTrials();
  return (
    <main className="page" style={{ wordBreak: 'keep-all', overflowWrap: 'anywhere' }}>
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <Back href="/invest" label="투자" />
      <div className="head" style={{ paddingTop: 0, display: 'block' }}>
        <h1>실험실</h1>
        <p className="sub" style={{ margin: '6px 0 0' }}>모든 진입 시점에서 {nw('S&P 500 Buy & Hold')}를 넘는 전략 탐색</p>
      </div>

      <section className="card dark">
        <h2 style={{ fontSize: 16 }}>트랙별 현황</h2>
        <table style={{ width: '100%', marginTop: 10, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="sub">
              <th style={{ textAlign: 'left', fontWeight: 500, padding: '4px 0' }}>트랙</th>
              {['시도', '유망', '통과'].map((h) => <th key={h} style={{ textAlign: 'right', fontWeight: 500 }}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {TRACKS.map(([n, a, b, c]) => (
              <tr key={n} style={{ borderTop: '1px solid var(--dark-line)' }}>
                <td style={{ padding: '8px 0' }}>{n}</td>
                {[a, b, c].map((v, i) => <td key={i} style={{ textAlign: 'right' }}>{v}</td>)}
              </tr>
            ))}
            <tr style={{ borderTop: '1px solid var(--dark-line)', fontWeight: 700 }}>
              <td style={{ padding: '8px 0' }}>합계</td><td style={{ textAlign: 'right' }}>1</td><td style={{ textAlign: 'right' }}>1</td><td style={{ textAlign: 'right' }}>0</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2 style={{ fontSize: 16 }}>검증 흐름</h2>
        <Timeline />
      </section>

      <section className="card">
        <h2 style={{ fontSize: 16 }}>검증 기준</h2>
        <div style={{ marginTop: 6 }}><Kv rows={CRITERIA} last /></div>
        <details style={{ marginTop: 8, borderTop: '1px solid var(--line)', paddingTop: 10 }}>
          <summary style={{ cursor: 'pointer', fontSize: 14, fontWeight: 600 }}>근거</summary>
          <div style={{ marginTop: 6 }}>
            {BASIS.map(([k, v]) => (
              <div key={k} style={{ ...KV_ROW, gridTemplateColumns: '76px minmax(0,1fr)' }}>
                <div style={{ fontSize: 13, fontWeight: 700 }}>{k}</div>
                <div style={{ fontSize: 13, lineHeight: 1.55, textAlign: 'left' }}>{nw(v)}</div>
              </div>
            ))}
          </div>
        </details>
      </section>

      <section className="card">
        <h2 style={{ fontSize: 16 }}>공통 규칙</h2>
        <div className="sub" style={{ marginTop: 2 }}>4개 트랙 모두 동일 · 점수 매기는 방법만 다름</div>
        <div style={{ marginTop: 6 }}><Kv rows={COMMON} last /></div>
      </section>

      <h2 style={{ fontSize: 15, margin: '20px 16px 0' }}>트랙별 실험</h2>
      {TRACK_CARDS.map((c) => (
        <section key={c.name} className="card">
          <div style={{ fontSize: 16, fontWeight: 700 }}>{c.name}</div>
          <div className="sub" style={{ marginTop: 2 }}>{c.desc}</div>
          <div style={{ marginTop: 6 }}><Kv rows={c.rows} /></div>
          <div style={{ marginTop: 10, fontSize: 13, fontWeight: 600 }}>시도 {c.counts[0]} · 유망 {c.counts[1]} · 통과 {c.counts[2]}</div>
          <div style={{ marginTop: 8 }}>
            {c.exp
              ? <div className="mx light" role="img" aria-label="실험 1개: 유망"><i className="hold" /></div>
              : <div className="sub">새 기준 실험 없음</div>}
          </div>
          {c.exp && (
            <div style={{ marginTop: 10 }}>
              <div className="sub">주요 실험</div>
              <div style={{ fontSize: 14, fontWeight: 700, marginTop: 2 }}>{c.exp.name}</div>
              <div className="muted" style={{ marginTop: 2 }}>{c.exp.note}</div>
            </div>
          )}
        </section>
      ))}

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
        <div style={{ marginTop: 8, borderTop: '1px solid var(--line)' }}>
          {ROUNDS.map((r) => <div key={r.round} className="row" style={{ fontSize: 13 }}>{r.title}</div>)}
        </div>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
