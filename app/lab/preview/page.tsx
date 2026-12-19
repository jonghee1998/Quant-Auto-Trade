import { Back, TabBar } from '../../../components/ui';
import LabMatrix from '../../../components/LabMatrix';
import { LAB_BRANCHES, LAB_FLOW, LAB_RULES, LAB_WHY } from '../../../lib/labPlan';
import { ROUNDS, labTally, labTrials } from '../../../lib/labRounds';

// 시안 화면: 고정 문구만 보여 주고 숫자를 계산하지 않는다(지난 실험 수치만 labRounds에서 읽음).
const STAGES = ['설계', '찾기', '확인', '실시간'] as const;

/** 단계 칸 4개: 지난 단계 → past, 지금 단계 → now, 남은 단계 → 나머지. */
function stageOf(i: number, step: number): 'past' | 'now' | 'rest' {
  return i < step ? 'past' : i === step ? 'now' : 'rest';
}

const BAR_COLOR = { past: '#C9CCD3', now: '#3CCB7F', rest: '#3A3E47' } as const;

export default function LabPreviewPage() {
  const t = labTally();
  const trials = labTrials();
  const last = ROUNDS[0]?.doc ?? '';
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
          새 기준으로 다시 시작했어요. 4갈래 중 규칙 갈래에 후보 1개가 있어요.
        </p>
        <div className="grid2" style={{ marginTop: 12 }}>
          {LAB_BRANCHES.map((b) => (
            <div key={b.name} style={{ border: '1px solid var(--dark-line)', borderRadius: 10, padding: 10 }}>
              <div style={{ fontSize: 14, fontWeight: 600 }}>{b.name}</div>
              <div className="sub" style={{ marginTop: 2 }}>{b.status}</div>
              <div style={{ display: 'flex', gap: 3, marginTop: 8 }} aria-hidden="true">
                {STAGES.map((s, i) => (
                  <span key={s} style={{ flex: 1, height: 6, borderRadius: 3, background: BAR_COLOR[stageOf(i, b.step)] }} />
                ))}
              </div>
            </div>
          ))}
        </div>
        <div className="sub" style={{ marginTop: 10 }}>막대 4칸은 설계, 찾기, 확인, 실시간 기록 순서예요. 초록이 지금 단계예요.</div>
      </section>

      <section className="card">
        <h2>우리 기준</h2>
        <div style={{ display: 'flex', alignItems: 'stretch', gap: 6, marginTop: 10 }}>
          {LAB_FLOW.map(([name, text], i) => (
            <div key={name} style={{ display: 'contents' }}>
              {i > 0 && <span className="muted" aria-hidden="true" style={{ alignSelf: 'center' }}>›</span>}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 13, fontWeight: 600 }}>{name}</div>
                <div className="sub" style={{ marginTop: 2 }}>{text}</div>
              </div>
            </div>
          ))}
        </div>
        <dl className="kv" style={{ margin: '14px 0 0', paddingTop: 12, borderTop: '1px solid var(--line)' }}>
          {LAB_RULES.map(([k, v]) => (
            <div key={k} style={{ display: 'contents' }}><dt>{k}</dt><dd>{v}</dd></div>
          ))}
        </dl>
      </section>

      <details className="card round" open>
        <summary>
          <h2>이렇게 정한 이유</h2>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <div style={{ marginTop: 10 }}>
          {LAB_WHY.map(([k, v]) => (
            <div key={k} style={{ padding: '6px 0', lineHeight: 1.5 }}>
              <b style={{ fontWeight: 600 }}>{k}</b> <span className="sub">{v}</span>
            </div>
          ))}
        </div>
      </details>

      <h2 className="sub" style={{ margin: '20px 16px 0', fontSize: 13, fontWeight: 600 }}>4갈래 실험</h2>
      {LAB_BRANCHES.map((b, n) => (
        <section key={b.name} className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
            <div>
              <div className="muted">갈래 {n + 1}</div>
              <div style={{ fontSize: 16, fontWeight: 600 }}>{b.name}</div>
            </div>
            <span className={`tag ${b.status === '후보 1' ? 'ok' : ''}`} style={{ flex: 'none', marginTop: 2 }}>{b.status}</span>
          </div>
          <p style={{ margin: '8px 0 0', fontSize: 14, lineHeight: 1.5 }}>{b.idea}</p>
          <dl className="kv" style={{ margin: '10px 0 0' }}>
            <dt>보는 것</dt><dd>{b.inputs}</dd>
            <dt>고르는 것</dt><dd>{b.picks}</dd>
            <dt>다시 배우기</dt><dd>{b.retrain}</dd>
          </dl>
          <div className="sub" style={{ marginTop: 12, fontWeight: 600 }}>첫 실험</div>
          <ol style={{ margin: '4px 0 0', paddingLeft: 20, fontSize: 13.5, lineHeight: 1.5 }}>
            {b.first.map(([name, why]) => (
              <li key={name}><b style={{ fontWeight: 600 }}>{name}</b> <span className="sub">{why}</span></li>
            ))}
          </ol>
          <div className="sub" style={{ marginTop: 12, fontWeight: 600 }}>진행</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 4, marginTop: 4 }}>
            {STAGES.map((s, i) => {
              const k = stageOf(i, b.step);
              const style = k === 'past'
                ? { background: 'var(--ink)', color: '#fff' }
                : k === 'now'
                  ? { background: '#E3F3E9', color: '#17633A', fontWeight: 600 }
                  : { background: '#EDEEE9', color: '#474B53' };
              return <span key={s} style={{ ...style, fontSize: 12, textAlign: 'center', padding: '5px 0', borderRadius: 6 }}>{s}</span>;
            })}
          </div>
        </section>
      ))}

      <details className="card round">
        <summary>
          <div>
            <h2>지난 실험 보관함</h2>
            <div className="sub" style={{ marginTop: 2 }}>{last}까지 · 시도 {trials}번 · 옛 기준으로 잰 기록</div>
          </div>
          <span className="chev" aria-hidden="true">›</span>
        </summary>
        <div className="sub" style={{ marginTop: 10 }}>
          옛 기준(1년 구간 55% 이상 이기기, DSR 0.5 이상)으로 잰 기록이에요. 지우지 않고 보관만 해요.
        </div>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>보류 {t.count.보류} · 탈락 {t.count.탈락}</div>
        <ul style={{ margin: '10px 0 0', padding: 0, listStyle: 'none', borderTop: '1px solid var(--line)' }}>
          {ROUNDS.map((r) => (
            <li key={r.round} style={{ padding: '8px 0', fontSize: 13.5, borderBottom: '1px solid var(--line)' }}>{r.title}</li>
          ))}
        </ul>
      </details>
      <TabBar on="invest" />
    </main>
  );
}
