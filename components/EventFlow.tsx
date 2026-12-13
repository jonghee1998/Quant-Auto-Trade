'use client';
import { useRef, useState, type ReactNode } from 'react';
import Spark from './Spark';
import { num } from '../lib/format';
import { shortDate } from '../lib/spark';
import { KIND_LABEL, afterText, moveText, searchedText, type EventMark } from '../lib/eventMarks';

const tone = (m: EventMark) => (m.kind === 'high' ? 'up' : m.kind === 'low' ? 'down' : (m.change ?? 0) >= 0 ? 'up' : 'down');

function title(m: EventMark): string {
  if (m.state === 'found' && m.row?.title) return m.row.title;
  if (m.state === 'none') return '이유를 찾지 못했어요';
  return '설명을 준비하고 있어요';
}

/** 지표 상세 '1년 흐름' 카드 + '1년 주요 사건' 카드. 점이나 목록을 누르면 차트 아래에 그날 무슨 일이 있었는지 펼친다.
 * 사건이 없으면 예전 화면 그대로(차트 + children). children은 차트 아래의 1년 중 위치·통계(서버에서 그림). */
export default function EventFlow({ points, digits, unit, marks, whyLabel, hidden, children }: {
  points: [string, number | null][]; digits: number; unit: string; marks: EventMark[]; whyLabel: string; hidden: number; children: ReactNode;
}) {
  const [sel, setSel] = useState<number | null>(marks.length ? marks[0].idx : null);
  const [pick, setPick] = useState<number | null>(marks.length ? 0 : null);
  const flow = useRef<HTMLElement>(null);
  const choose = (i: number | null, k: number | null) => { setSel(i); setPick(k); };
  const m = pick == null ? null : marks[pick];
  const fmt = (v: number) => `${num(v, digits)}${unit}`;
  const mv = m ? moveText(m) : null;
  return (
    <>
      <section className="card" ref={flow}>
        <h2>1년 흐름</h2>
        {marks.length ? (
          <>
            <Spark points={points} digits={digits} unit={unit} marks={marks.map((x) => ({ idx: x.idx, grey: x.state === 'none' }))}
              selected={sel} picked={pick} onSelect={choose} />
            <div className="evlegend"><span><i />주요 사건</span><span><i className="g" />이유 못 찾음</span><span>점을 눌러 보세요</span></div>
            {m && mv && (
              <div className={`evpanel${m.state === 'found' ? '' : ' none'}`} key={m.date} aria-live="polite">
                <div className="meta">
                  <b>{shortDate(m.date)}</b>
                  <span className="tag">{KIND_LABEL[m.kind]}</span>
                  {(m.extreme ?? []).filter((e) => e !== m.kind).map((e) => <span key={e} className="tag">{e === 'high' ? '1년 최고' : '1년 최저'}</span>)}
                  <span><span className={tone(m)}>{m.kind === 'high' || m.kind === 'low' ? fmt(m.value ?? 0) : mv.move}</span>
                    {m.kind === 'high' || m.kind === 'low' ? ` · ${mv.move}` : mv.scale ? ` · ${mv.scale}` : ''}</span>
                </div>
                <h3>{title(m)}</h3>
                <dl>
                  {m.state === 'found' && m.row && <>
                    <div><dt>무슨 일이 있었나</dt><dd>{m.row.what}</dd></div>
                    <div><dt>{whyLabel}</dt><dd>{m.row.why}</dd></div>
                  </>}
                  {m.state === 'none' && <>
                    <div><dt>무슨 일이 있었나</dt><dd>이 날짜 앞뒤 기사에서 값이 크게 움직인 이유를 설명하는 내용을 찾지 못했어요.</dd></div>
                    <div><dt>{whyLabel}</dt><dd>근거 없이 추측해서 채우지 않아요. 그래서 회색 점으로 표시하고, 크게 움직였다는 사실만 남겨 뒀어요.</dd></div>
                  </>}
                  {m.state === 'pending' && <div><dt>무슨 일이 있었나</dt><dd>크게 움직인 날이라 아침 브리프가 그날 기사를 찾아 읽고 설명을 써요. 다음 날 아침에 채워져요.</dd></div>}
                  <div><dt>그 뒤 흐름</dt><dd>{afterText(m, fmt)}</dd></div>
                  {m.state === 'found' && m.row && m.row.sources.length > 0 && (
                    <div><dt>근거 기사 {m.row.sources.length}건</dt><dd><ul className="srcs">
                      {m.row.sources.map((s) => (
                        <li key={s.url}><a href={s.url} target="_blank" rel="noopener noreferrer"><b>{s.outlet}</b> · {shortDate(s.date)} · {s.title}</a></li>
                      ))}
                    </ul></dd></div>
                  )}
                  {m.state === 'none' && m.row && <div><dt>찾아본 기록</dt><dd>{searchedText(m.row)}</dd></div>}
                </dl>
                <div className="foot">
                  <span>{m.state === 'found' ? 'AI가 기사를 읽고 쓴 해석이라 틀릴 수 있어요' : ''}</span>
                  <button type="button" className="evclose" onClick={() => choose(null, null)}>닫기</button>
                </div>
              </div>
            )}
          </>
        ) : <Spark points={points} digits={digits} unit={unit} />}
        {children}
      </section>
      {marks.length > 0 && (
        <section className="card">
          <h2>1년 주요 사건</h2>
          <ul className="evlist">
            {marks.map((x, k) => {
              const t = moveText(x);
              return (
                <li key={x.date}>
                  <button type="button" className={pick === k ? 'on' : ''} aria-pressed={pick === k}
                    onClick={() => {
                      choose(x.idx, k);
                      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
                      flow.current?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
                    }}>
                    <span className={`d${x.state === 'none' ? ' g' : ''}`} />
                    <span><span className="t">{title(x)}</span><br /><span className="sub">{shortDate(x.date)} · {KIND_LABEL[x.kind]}</span></span>
                    <span className={`r ${x.state === 'none' ? '' : tone(x)}`}>{x.kind === 'high' || x.kind === 'low' ? fmt(x.value ?? 0) : t.move.replace(/^(하루|5일 동안) /, '')}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          {hidden > 0 && <p className="muted" style={{ marginTop: 6 }}>1년이 지난 사건 {hidden}개는 숨겼어요.</p>}
        </section>
      )}
    </>
  );
}
