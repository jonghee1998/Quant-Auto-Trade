import Link from 'next/link';
import { Back, Connecting, StaleNote, TermsLink } from '../../../components/ui';
import { briefState, quoteWords, staleNote, withDay } from '../../../lib/briefAge';
import EventFlow from '../../../components/EventFlow';
import Star from '../../../components/Star';
import { getMarket } from '../../../lib/source';
import { getDetail, type Related } from '../../../lib/detail';
import { getEvents } from '../../../lib/events';
import { buildMarks } from '../../../lib/eventMarks';
import { sparkPoints } from '../../../lib/spark';
import { num, pct, quoteDigits, sentences, whyTitle } from '../../../lib/format';

export const dynamic = 'force-dynamic';

const SOURCE: Record<string, string> = {
  spx: 'Tiingo(미국 ETF 종가)', ndx: 'Tiingo(미국 ETF 종가)', korea: '금융위원회 지수시세(data.go.kr)', kosdaq: '금융위원회 지수시세(data.go.kr)',
  vkospi: '금융위원회 지수시세(data.go.kr)', usdkrw: 'FRED(발표일 기준)', vix: 'FRED(발표일 기준)',
  copper: 'Westmetall(LME 현금가, 참고용·다음 날 반영)', dollar: 'FRED(발표일 기준, 매주 발표)', us10y: 'FRED(발표일 기준)',
  wti: 'FRED(발표일 기준)',
};

// 사건 칸 '왜 … 움직였나' 이름(지표마다 자연스럽게)
const WHY_LABEL: Record<string, string> = {
  spx: '왜 S&P 500이 움직였나', ndx: '왜 나스닥 100이 움직였나', korea: '왜 코스피가 움직였나', kosdaq: '왜 코스닥이 움직였나',
  usdkrw: '왜 환율이 움직였나', vix: '왜 VIX가 움직였나', vkospi: '왜 VKOSPI가 움직였나', copper: '왜 구리 값이 움직였나',
  dollar: '왜 달러가 움직였나', us10y: '왜 금리가 움직였나', wti: '왜 유가가 움직였나',
};

function corrText(c: number | null | undefined): string | null {
  if (c == null) return null;
  if (c >= 0.3) return `같이 움직임 ${c.toFixed(1)}`;
  if (c <= -0.3) return `반대로 움직임 ${c.toFixed(1).replace('-', '−')}`;
  return '관계 약함';
}

function RelatedRows({ title, rows }: { title: string; rows: Related[] }) {
  return (
    <div style={{ marginTop: 10 }}>
      <div className="sub" style={{ fontWeight: 600 }}>{title}</div>
      {rows.map((r) => {
        const c = corrText(r.corr);
        const m = r.m1 == null ? '' : r.m1Kind === 'pct' ? `${r.m1 >= 0 ? '+' : '−'}${Math.abs(r.m1).toFixed(1)}%` : `${r.m1 >= 0 ? '+' : '−'}${Math.abs(r.m1).toFixed(2)}`;
        const body = (
          <>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: 14, display: 'flex', gap: 6, alignItems: 'baseline', flexWrap: 'wrap' }}>{r.name}{r.tags?.map((t) => <span key={t} className="tag">{t}</span>)}</div>
              <div className="sub">{r.why ?? `${r.state}, ${r.date} 값`}</div>
              {c && <div className="sub">{c}</div>}
            </div>
            <div style={{ textAlign: 'right' }}><div className="b" style={{ fontSize: 14 }}>{num(r.value, 2)}</div><div className="sub">{m}</div></div>
          </>
        );
        return r.link
          ? <Link key={r.id} href={r.link} className="row" style={{ alignItems: 'flex-start' }}>{body}</Link>
          : <div key={r.id} className="row" style={{ alignItems: 'flex-start' }}>{body}</div>;
      })}
    </div>
  );
}

export default async function Indicator({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [d, det0] = await Promise.all([getMarket(), getDetail(`Q:${id}`)]); // 둘을 동시에 읽는다
  const q = d.quotes.find((x) => x.id === id);
  const state = briefState(d.asOf, Date.now());
  const det =q ? det0 : null;
  const lv = det?.level;
  const dg = quoteDigits(id, q?.unit);
  const why = q ? d.ai.quoteWhy?.[id] : undefined;
  const [whyFirst, ...whyRest] = why ? sentences(why.text) : [];
  const qd: unknown = d.ai.quoteDates;
  const written = qd && typeof qd === 'object' && !Array.isArray(qd) ? (qd as Record<string, unknown>)[id] : undefined;
  const title = q ? quoteWords(state, { date: q.date, asOf: d.asOf, hasWhy: !!why, written }) : null;
  const chartDates = det ? sparkPoints(det.chart).map((p) => p[0]) : [];
  const ev = det?.group && det.events?.some((e) => e.show) && chartDates.length ? await getEvents(det.group, chartDates[0]) : { rows: [], older: [] };
  const marks = det ? buildMarks(chartDates, det.events, ev.rows) : [];
  return (
    <main className="page">
      <Back href="/" label="시장" />
      {d.sample || !q ? <Connecting reason={d.sample ? d.sampleReason : '아직 없는 지표예요'} /> : <div style={{ padding: '0 16px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h1 style={{ margin: 0, fontSize: 22 }}>{q.name}</h1>
          <Star id={`Q:${q.id}`} />
        </div>
        <div className="b" style={{ fontSize: 28, marginTop: 4 }}>{num(q.value, dg)}{q.unit ?? ''}</div>
        <div className="sub">{withDay(q.note ?? `한 달 ${pct(q.m1)}, 1년 ${pct(q.y1, 0)}`, q.date, d.asOf, q.change)}</div>
      </div>}
      {q && !d.sample && (
        <>
          <StaleNote text={staleNote(state, d.asOf)} />
          <section className="card dark brief">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="sub">{title && whyTitle(q.change, title.up, title.down, title.flat)}</span>
              <span className="tag">AI 해석</span>
            </div>
            {why ? (
              <>
                <p className="lead" style={{ fontSize: 18 }}>{whyFirst}</p>
                {whyRest.length > 0 && <div className="read" style={{ marginTop: 8 }}><ul>{whyRest.map((x) => <li key={x}>{x}</li>)}</ul></div>}
              </>
            ) : <p className="lead" style={{ fontSize: 18 }}>근거를 찾지 못했습니다.</p>}
          </section>
          {why && (
            <section className="card">
              <h2>근거</h2>
              {why.evidence.map((e) => (
                <div key={e.label} className="row" style={{ fontSize: 14, alignItems: 'flex-start' }}>
                  <span style={{ display: 'flex', gap: 8, alignItems: 'baseline', lineHeight: 1.5 }}><span className="tag" style={{ flex: 'none' }}>{e.type}</span><span>{e.label}</span></span>
                  {e.url && <a href={e.url} target="_blank" rel="noopener noreferrer" className="sub" style={{ flex: 'none', textDecoration: 'underline' }}>출처</a>}
                </div>
              ))}
              <div className="sub" style={{ marginTop: 6 }}>AI 해석은 틀릴 수 있어요.</div>
            </section>
          )}
        </>
      )}
      {q && (det && lv ? (
        <EventFlow points={det.chart} digits={dg} unit={q.unit ?? ''} marks={marks} whyLabel={WHY_LABEL[id] ?? '왜 값이 움직였나'} hidden={ev.older.length}>
          <div style={{ marginTop: 12 }}>
            <div className="sub">1년 중 위치 {lv.pos == null ? '—' : `${lv.pos}%`} (최저 {num(lv.low1, dg)} ~ 최고 {num(lv.high1, dg)})</div>
            <div className="bar" style={{ marginTop: 6 }}>
              {lv.pos != null && <span style={{ position: 'absolute', left: `calc(${lv.pos}% - 6px)`, top: -2, width: 12, height: 12, borderRadius: 6, background: 'var(--ink)' }} />}
            </div>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 8, marginTop: 14, fontSize: 13 }}>
            <div><div className="sub">{lv.years && lv.years < 9.5 ? `${lv.years}년` : '10년'} 평균</div><div className="b">{num(lv.avg10, dg)}</div></div>
            <div><div className="sub">최고</div><div className="b">{num(lv.max10, dg)}</div></div>
            <div><div className="sub">최저</div><div className="b">{num(lv.min10, dg)}</div></div>
          </div>
        </EventFlow>
      ) : <Connecting reason="1년 흐름·통계는 다음 수집 뒤 채워져요" />)}
      {det && ((det.specific?.length ?? 0) > 0 || (det.related?.length ?? 0) > 0) && (
        <section className="card">
          <h2>함께 보는 지표</h2>
          {(det.specific?.length ?? 0) > 0 && <RelatedRows title="이 지표와 이어진 것" rows={det.specific!} />}
          {(det.related?.length ?? 0) > 0 && <RelatedRows title="시장 전체 분위기(공통)" rows={det.related!} />}
          <div className="sub" style={{ marginTop: 8 }}>한 달 전과 비교해요. 줄을 누르면 그 지표·종목 화면으로 가요(화면이 있는 것만). 라벨은 고른 이유예요: 정석 지표는 경제적으로 이어진 것, 요즘 같이/반대로 움직임은 최근 3개월 등락, 상관으로 고름은 1년 상관이 높아 더한 것. 상관은 원인이 아니고, 최근 3개월은 짧아서 우연히 같아 보일 수도 있어요.</div>
        </section>
      )}
      <div className="muted" style={{ margin: '12px 16px 0' }}>출처: {SOURCE[id] ?? 'FRED'}.{id === 'copper' ? '' : ' 백테스트는 발표일 이후에만 이 값을 씁니다.'}</div>
      <TermsLink />
    </main>
  );
}
