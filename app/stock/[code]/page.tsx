import Link from 'next/link';
import { Back, Connecting, Planned, StaleNote, TermsLink } from '../../../components/ui';
import { briefState, staleNote } from '../../../lib/briefAge';
import { getMarket } from '../../../lib/source';
import { getDetail } from '../../../lib/detail';
import { getFilings } from '../../../lib/filings';
import { getNote, writtenLabel } from '../../../lib/notes';
import { gapCard, noteGap } from '../../../lib/noteGap';
import EventFlow from '../../../components/EventFlow';
import Star from '../../../components/Star';
import WatchHint from '../../../components/WatchHint';
import { getEvents } from '../../../lib/events';
import { buildMarks } from '../../../lib/eventMarks';
import { sparkPoints } from '../../../lib/spark';
import { asOfText, noFundText, noRevenue, num, pct, pp, sentences, tone } from '../../../lib/format';

export const dynamic = 'force-dynamic';

export default async function Stock({ params, searchParams }: { params: Promise<{ code: string }>; searchParams: Promise<{ m?: string }> }) {
  const { code } = await params;
  const { m } = await searchParams;
  const early = m ? getDetail(`${m}:${code}`) : null; // 시장을 알면 요약과 동시에 읽는다
  const earlyNote = m ? getNote(`${m}:${code}`) : null; // 글도 시장을 알면 요약과 동시에 읽는다
  const d = await getMarket();
  const item = d.universe.find((i) => i.code === code && (!m || i.market === m)) ?? d.universe.find((i) => i.code === code);
  const state = briefState(d.asOf, d.gap, Date.now());
  const noteRead = !item ? null : earlyNote && item.market === m ? await earlyNote : await getNote(`${item.market}:${item.code}`);
  const why = noteRead?.note ?? undefined;     // 종목 설명 표의 글(없거나 못 읽으면 '글 없음')
  const [whyFirst, ...whyRest] = sentences(why?.text);
  // 공시는 재무 카드와 같은 조건(주식·KR/US)에서만, 상세 읽기와 동시에 시작한다
  const filingsP = item && item.kind === '주식' && item.market !== 'W' ? getFilings(item.market, item.code) : null;
  const det = !item ? null : early && item.market === m ? await early : await getDetail(`${item.market}:${item.code}`);
  const filings = filingsP ? await filingsP : null;
  const st = det?.stats;
  const f = det?.fund;
  const KR = item?.market === 'KR';
  const r = item?.r ?? [null, null, null];
  const b = d.bench[item?.market ?? 'US'];
  // 주요 사건: 누군가 ★한 종목만 수집이 후보를 만든다(det.group = 'US:AAPL' 꼴). 없으면 예전 차트 그대로.
  const chartDates = det ? sparkPoints(det.chart).map((p) => p[0]) : [];
  const ev = det?.group && det.events?.some((e) => e.show) && chartDates.length ? await getEvents(det.group, chartDates[0]) : { rows: [], older: [] };
  const marks = det?.group ? buildMarks(chartDates, det.events, ev.rows) : [];
  return (
    <main className="page">
      <Back href="/trend" label="트렌드" />
      <div style={{ padding: '0 16px' }}>
        <div className="sub">{code} · {item ? `${item.market === 'KR' ? '한국' : item.market === 'W' ? '나라별' : '미국'} ${item.kind}` : '정보 없음'}</div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h1 style={{ margin: '2px 0 0', fontSize: 22 }}>{item?.name ?? code}</h1>
          {item && <Star id={`${item.market}:${item.code}`} />}
        </div>
        {item && <WatchHint id={`${item.market}:${item.code}`} />}
      </div>
      {!d.sample && item && <StaleNote text={staleNote(state, d.asOf)} />}
      {d.sample || !item ? <Connecting reason={d.sample ? d.sampleReason : '아직 수집 대상 아닌 종목'} /> : <section className="card">
        <h2>기간 수익률</h2>
        <div style={{ display: 'grid', gridTemplateColumns: '72px repeat(3,minmax(0,1fr))', rowGap: 8, fontSize: 13, textAlign: 'right', marginTop: 8 }}>
          <span /><span className="sub">1개월</span><span className="sub">3개월</span><span className="sub">6개월</span>
          <span style={{ textAlign: 'left' }}>이 종목</span>{r.map((v, i) => <span key={i} className={tone(v)}>{pct(v)}</span>)}
          <span style={{ textAlign: 'left' }}>기준</span>{b.map((v, i) => <span key={i}>{pct(v)}</span>)}
          <span style={{ textAlign: 'left' }} className="b">차이</span>{r.map((v, i) => { const bi = b[i]; const diff = v == null || bi == null ? null : v - bi; return <span key={i} className={`b ${tone(diff)}`}>{pp(diff)}</span>; })}
        </div>
      </section>}
      {why ? (
        <>
          <section className="card dark brief">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span className="sub">{['왜 움직였나', writtenLabel(why.askedAt)].filter(Boolean).join(' · ')}</span>
              <span className={`tag ${why.confidence === '높음' ? 'ok' : why.confidence === '낮음' ? 'warn' : ''}`}>AI 해석, 확신 {why.confidence}</span>
            </div>
            <p className="lead" style={{ marginTop: 8, fontSize: 18, fontWeight: 600, lineHeight: 1.45, letterSpacing: '-0.01em' }}>{whyFirst}</p>
            {whyRest.length > 0 && (
              <div className="read" style={{ marginTop: 8 }}><ul>{whyRest.map((x) => <li key={x}>{x}</li>)}</ul></div>
            )}
            {why.tags.length > 0 && <div className="chips" style={{ marginTop: 12 }}>{why.tags.map((t) => <span key={t} className="tag">{t}</span>)}</div>}
          </section>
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
        </>
      ) : item && <GapCard card={noteRead === null ? { tag: '', line: 'AI 해석을 불러오지 못함' } : gapCard(noteGap(noteRead.row || noteRead.askedAt || noteRead.since ? { askedAt: noteRead.askedAt, since: noteRead.since } : null, d.notes, Date.now()))} />}
      {item && (st && st.days >= 20 ? (
        <EventFlow points={det?.chart ?? []} digits={KR ? 0 : 2} unit="" marks={marks} whyLabel="왜 주가가 움직였나" hidden={ev.older.length} title="1년 흐름과 위험">
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2,minmax(0,1fr))', gap: '10px 12px', marginTop: 12, fontSize: 13 }}>
            <Stat label="52주 위치" value={st.pos == null ? '—' : `${st.pos}%`} hint={`최저 ${num(st.low, 2)} ~ 최고 ${num(st.high, 2)} 사이(100% = 최고)`} />
            <Stat label="장기 추세" value={st.ma200 == null ? '—' : st.ma200 >= 0 ? '200일선 위' : '200일선 아래'} hint={st.ma200 == null ? '데이터 200일 미만' : `200일 평균보다 ${pct(st.ma200)}`} />
            <Stat label="최대 낙폭(1년)" value={st.mdd == null ? '—' : `${st.mdd}%`} hint="1년 고점에서 가장 많이 빠진 폭" />
            <Stat label="변동성(1년)" value={st.vol == null ? '—' : `연 ${st.vol}%`} hint="클수록 출렁임이 커요. S&P 500은 15~20%" />
            <Stat label="베타" value={st.beta == null ? '—' : String(st.beta)} hint={`${item.market === 'KR' ? '코스피' : 'S&P 500'}가 1% 움직일 때의 평균 움직임`} />
            <Stat label="데이터" value={`${st.days}거래일`} hint={`${asOfText(det?.asOf, det?.date)} 기준`} />
          </div>
        </EventFlow>
      ) : <Connecting reason="1년 흐름·위험은 다음 수집 뒤 표시" />)}
      {item && item.kind === '주식' && item.market !== 'W' ? (<>{f && f.quarters.length ? (
        <section className="card">
          <h2>재무 <span className="sub" style={{ fontWeight: 400 }}>{item.market === 'KR' ? '전자공시(OpenDART)' : '미국 SEC 공시'}, {f.filed} 접수분까지</span></h2>
          {(f.per != null || f.pbr != null) && (
            <div style={{ display: 'flex', gap: 16, marginTop: 8, fontSize: 13 }}>
            <span>PER <b>{f.per ?? '—'}</b>{f.perBasis ? <span className="sub"> ({f.perBasis})</span> : null}</span>
            <span>PBR <b>{f.pbr ?? '—'}</b></span>
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 0.8fr', rowGap: 6, fontSize: 13, textAlign: 'right', marginTop: 10 }}>
            <span className="sub" style={{ textAlign: 'left' }}>분기 끝</span><span className="sub">매출</span><span className="sub">{KR ? '영업이익' : '순이익'}</span><span className="sub">매출 1년 전 대비</span>
            {f.quarters.slice().reverse().map((q) => (
              <Quarter key={q.end} q={q} op={KR} />
            ))}
          </div>
          <div className="sub" style={{ marginTop: 8, lineHeight: 1.5 }}>{KR ? '단위 억 원, 연결 기준(없으면 개별). 4분기는 연간에서 3분기 누적을 뺀 값.' : '단위 억 달러.'} PER은 시가총액 ÷ 1년 이익, PBR은 시가총액 ÷ 순자산. 낮을수록 싸요.{noRevenue(f.quarters) ? ' 이 회사는 모은 공시 자료에 매출 항목이 없어 —로 보여요.' : ''}</div>
        </section>
      ) : noFundText(item.market, item.code) ? (
        <section className="card"><div className="sub">{noFundText(item.market, item.code)}</div></section>
      ) : <Connecting reason="재무는 다음 수집 뒤 표시" />}
        {filings == null ? <Connecting reason="공시는 수집이 연결되면 표시" /> : filings.length === 0 ? (
          <section className="card"><div className="sub">최근 90일 공시가 없어요</div></section>
        ) : (
          <section className="card">
            <h2>최근 공시 <span className="sub" style={{ fontWeight: 400 }}>{KR ? '전자공시(OpenDART)' : '미국 SEC 공시'}, 최근 90일</span></h2>
            {filings.map((x) => (
              <div key={x.id} className="row" style={{ fontSize: 14, alignItems: 'flex-start' }}>
                <span style={{ display: 'flex', gap: 8, alignItems: 'baseline', lineHeight: 1.5 }}>
                  <span className="tag" style={{ flex: 'none' }}>{x.label}</span>
                  <span>{x.title} <span className="sub">{md(x.day)}</span></span>
                </span>
                {x.url && <a href={x.url} target="_blank" rel="noopener noreferrer" className="sub" style={{ flex: 'none', textDecoration: 'underline' }}>원문</a>}
              </div>
            ))}
            <div className="sub" style={{ marginTop: 6 }}>접수일 기준이에요. 같은 날 안의 순서는 정확하지 않을 수 있어요.</div>
          </section>
        )}
      </>) : item && (
        null
      )}
      <TermsLink />
    </main>
  );
}

/** 글이 없을 때의 카드: 제목 'AI 해석', 오른쪽 작은 표시(tag가 비면 없음)와 아래 한 줄 */
function GapCard({ card }: { card: { tag: string; line: string } }) {
  return (
    <section className="card">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2>AI 해석</h2>
        {card.tag && <span className="tag">{card.tag}</span>}
      </div>
      <div className="sub" style={{ marginTop: 6, lineHeight: 1.5 }}>{card.line}</div>
    </section>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div>
      <div className="sub">{label}</div>
      <div className="b" style={{ fontSize: 16, marginTop: 2 }}>{value}</div>
      <div className="sub" style={{ lineHeight: 1.4, marginTop: 2 }}>{hint}</div>
    </div>
  );
}

/** 'YYYY-MM-DD' → 'M.D'(앞 0 없음). */
const md = (day: string) => `${Number(day.slice(5, 7))}.${Number(day.slice(8, 10))}`;

const eok =(v: number | null) => (v == null ? '—' : (v / 1e8).toLocaleString('ko-KR', { maximumFractionDigits: 0 }));

function Quarter({ q, op }: { q: { end: string; revenue: number | null; netIncome: number | null; opIncome?: number | null; revYoY: number | null }; op: boolean }) {
  return (
    <>
      <span style={{ textAlign: 'left' }}>{q.end.slice(2, 7).replace('-', '.')}</span>
      <span>{eok(q.revenue)}</span>
      <span className={tone(op ? q.opIncome ?? null : q.netIncome)}>{eok(op ? q.opIncome ?? null : q.netIncome)}</span>
      <span className={tone(q.revYoY)}>{pct(q.revYoY)}</span>
    </>
  );
}
