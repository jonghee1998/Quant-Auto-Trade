import type { ReactNode } from 'react';
import Link from 'next/link';
import { Back, TabBar } from '../../components/ui';
import { ROUNDS, labTrials } from '../../lib/labRounds';
import { getTrackRecord } from '../../lib/labRecord';
import { BASIS, COMMON, CRITERIA, STEPS, TRACK_CARDS, TRACK_EXPS, mergeExps, trackCells, trackHighlights, trackTally } from '../../lib/labTracks';

export const dynamic = 'force-dynamic'; // 배포 때 만든 화면을 재사용하지 않고 요청마다 DB에서 읽는다

const NO_RECORD = '실험 기록을 확인하지 못했어요.';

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

export default async function LabPage() {
  const trials = labTrials();
  const exps = mergeExps(await getTrackRecord());
  const tally = trackTally(exps ?? TRACK_EXPS); // 못 읽었으면(null) 손으로 적은 줄의 통과 수만 보인다
  const shown = (v: number) => (exps ? v : '–');
  return (
    <main className="page" style={{ wordBreak: 'keep-all', overflowWrap: 'anywhere' }}>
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
            {tally.rows.map((r) => (
              <tr key={r.track} style={{ borderTop: '1px solid var(--dark-line)' }}>
                <td style={{ padding: '8px 0' }}>{r.name}</td>
                {[shown(r.tries), shown(r.promising), r.passed].map((v, i) => <td key={i} style={{ textAlign: 'right' }}>{v}</td>)}
              </tr>
            ))}
            <tr style={{ borderTop: '1px solid var(--dark-line)', fontWeight: 700 }}>
              <td style={{ padding: '8px 0' }}>합계</td>
              <td style={{ textAlign: 'right' }}>{shown(tally.total.tries)}</td>
              <td style={{ textAlign: 'right' }}>{shown(tally.total.promising)}</td>
              <td style={{ textAlign: 'right' }}>{tally.total.passed}</td>
            </tr>
          </tbody>
        </table>
        {!exps && <div className="sub" style={{ marginTop: 6 }}>{NO_RECORD}</div>}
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
      {TRACK_CARDS.map((c) => {
        const n = tally.rows.find((r) => r.track === c.id)!;
        const cells = exps ? trackCells(c.id, exps) : [];
        const picks = exps ? trackHighlights(c.id, exps) : [];
        return (
          <section key={c.id} className="card">
            <div style={{ fontSize: 16, fontWeight: 700 }}>{c.name}</div>
            <div className="sub" style={{ marginTop: 2 }}>{c.desc}</div>
            <div style={{ marginTop: 6 }}><Kv rows={c.rows} /></div>
            <div style={{ marginTop: 10, fontSize: 13, fontWeight: 600 }}>시도 {shown(n.tries)} · 유망 {shown(n.promising)} · 통과 {n.passed}</div>
            <div style={{ marginTop: 8 }}>
              {cells.length > 0
                ? <div className="mx light" role="img" aria-label={`실험 ${n.tries}개: 유망 ${n.promising}·통과 ${n.passed}`}>{cells.map((k, i) => <i key={i} className={k} />)}</div>
                : <div className="sub">{exps ? '새 기준 실험 없음' : NO_RECORD}</div>}
            </div>
            {picks.length > 0 && (
              <div style={{ marginTop: 10 }}>
                <div className="sub">주요 실험</div>
                {picks.map((e) => (
                  <div key={e.id} style={{ marginTop: 2 }}>
                    <div style={{ fontSize: 14, fontWeight: 700, marginTop: 2 }}>{e.name}</div>
                    <div className="muted" style={{ marginTop: 2 }}>{e.note}</div>
                  </div>
                ))}
              </div>
            )}
          </section>
        );
      })}

      <Link href="/lab/archive" className="card" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
          <div>
            <h2>지난 실험 보관함</h2>
            <div className="sub" style={{ marginTop: 2 }}>{ROUNDS[0].doc}까지 · 시도 {trials}회 · 기존 기준</div>
          </div>
          <span className="chev" aria-hidden="true" style={{ color: 'var(--sub)', flex: 'none' }}>›</span>
        </div>
      </Link>
      <TabBar on="invest" />
    </main>
  );
}
