import Link from 'next/link';
import { Connecting, TabBar, MarketSeg, Read, Signed, StaleNote } from '../components/ui';
import { briefState, briefWords, changeNote, dayText, dotColor, gapNotes, quoteDay, staleNote, withDay } from '../lib/briefAge';
import AccountLink from '../components/AccountLink';
import { getMarket } from '../lib/source';
import { num, pct, isWarnLevel, moveLabel, quoteDigits, sentences, shortName, tone } from '../lib/format';
import HotNews from './HotNews';

export const dynamic = 'force-dynamic'; // 배포 때 만든 화면을 재사용하지 않고 요청마다 DB에서 읽는다

const LIGHT: Record<string, [string, string]> = {
  green: ['var(--ok)', '초록'], yellow: ['#D99A1E', '노랑 (주의)'], red: ['var(--up)', '빨강'], none: ['var(--edge)', '—'],
};

export default async function Today() {
  const d = await getMarket();
  const { asOf: AS_OF, quotes: QUOTES, summary: SUMMARY, trendLight: TREND_LIGHT, breadth: BREADTH, news: NEWS } = d;
  const green = TREND_LIGHT.state === 'green';
  const AI = d.ai;
  const SIG = d.signals;
  const [HEAD, ...REST] = sentences(AI.today ? AI.today.what : SUMMARY); // 첫 문장만 크게, 나머지는 본문으로
  const TOP = QUOTES.filter((q) => q.change != null).slice(0, 3); // 브리핑 아래 한 줄: 맨 위 지표 3개의 오늘 변화
  const nowMs = Date.now();
  const state = briefState(d.asOf, d.gap, nowMs);
  const W = briefWords(d.asOf, nowMs);
  const GAP = gapNotes(d.gap, nowMs); // 마지막 시세 뒤로 값이 없는 날의 까닭(나라마다 한 줄)
  return (
    <main className="page">
      <div className="head">
        <h1>시장</h1>
        <div className="headr">
          <Link href="/data" className="sub" style={{ display: 'flex', alignItems: 'center', gap: 6, height: 44 }}>
            <span className="dot" style={{ background: dotColor(d.sample, state), borderRadius: 5 }} />{AS_OF} 기준
          </Link>
          <AccountLink />
        </div>
      </div>
      <MarketSeg on="today" />
      {d.sample ? <Connecting reason={d.sampleReason} /> : <>
      <StaleNote text={staleNote(state, d.asOf)} />
      <section className="card dark brief">
        <div className="sub" style={{ display: 'flex', justifyContent: 'space-between' }}>
          <span>{W.brief}</span><span>{AI.today ? 'AI 작성' : ''}</span>
        </div>
        {GAP.map((t) => <div key={t} className="sub" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{t}</div>)}
        <p className="lead">{HEAD}</p>
        {!AI.today && REST.length > 0 && <p className="body">{REST.join(' ')}</p>}
        {TOP.length > 0 && (
          <div className="ticker">
            {TOP.map((q) => (
              <div key={q.id}>
                <div className="sub">{shortName(q.name)}</div>
                <div className={`chg ${tone(q.change)}`}>{q.changeText ?? pct(q.change)}</div>
                {quoteDay(q.date, d.asOf) === 'other' && <div className="sub">{dayText(q.date)}</div>}
              </div>
            ))}
          </div>
        )}
        {AI.today ? (
          <>
            <p className="body">
              {REST.length > 0 && <>{REST.join(' ')} </>}{AI.today.why}
              {AI.today.why_news[0] && <> <Link href={`/news/${AI.today.why_news[0]}`} style={{ color: '#9CC3FF', whiteSpace: 'nowrap' }}>근거 기사</Link></>}
            </p>
            {AI.today.next.length > 0 && <div className="nexthead">지켜볼 일</div>}
            {AI.today.next.map((x) => (
              <div key={x.what} className="next">
                <div className="what">{x.when && <span className="when">{x.when}</span>}{x.what}</div>
                {x.expect && <div className="why">{x.expect}</div>}
                {x.good && <div className="case"><span className="mark up">좋으면</span><span>{x.good}</span></div>}
                {x.bad && <div className="case"><span className="mark down">나쁘면</span><span>{x.bad}</span></div>}
                {x.why && <div className="why">{x.why}</div>}
              </div>
            ))}
          </>
        ) : <div className="sub" style={{ marginTop: 10 }}>AI 브리핑은 매일 수집 뒤 작성</div>}
      </section>
      {SIG && SIG.items.length ? (
        <section className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <h2 style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <span className="lamp" aria-hidden="true">
                {(['red', 'yellow', 'green'] as const).map((c) => <i key={c} className={SIG.state === c ? `on ${c}` : ''} />)}
              </span>
              시장 신호등 {LIGHT[SIG.state ?? 'none'][1]}
            </h2>
            <span className="sub">{SIG.items.length}개 중 {SIG.good}개 좋음</span>
          </div>
          <div style={{ marginTop: 6 }}>
            {SIG.items.map((s) => (
              <div key={s.key} className="row" style={{ alignItems: 'flex-start' }}>
                <div><div style={{ fontSize: 14, fontWeight: 500 }}>{s.title}</div><div className="sub" style={{ marginTop: 1 }}>{s.text}</div></div>
                <span className={`tag ${s.good === null ? '' : s.good ? 'ok' : 'up'}`} style={{ flex: 'none', marginTop: 2 }}>{s.good === null ? '판단 못 함' : s.good ? '좋음' : '나쁨'}</span>
              </div>
            ))}
          </div>
          <div className="muted" style={{ paddingTop: 8, borderTop: '1px solid var(--line)' }}>좋음 3개면 초록, 2개 노랑, 1개 이하 빨강. 매매 신호 아님.</div>
        </section>
      ) : (
        <section className="card">
          <h2>시장 추세 신호등 {TREND_LIGHT.state === null ? '—' : green ? '초록' : '빨강'}</h2>
          <div className="sub" style={{ marginTop: 4 }}>S&amp;P 500이 200일 평균선보다 {pct(TREND_LIGHT.gapPct)}, {BREADTH.total}개 업종 중 {BREADTH.above}개가 장기 추세 위</div>
        </section>
      )}
      <section className="card" style={{ paddingTop: 4, paddingBottom: 4 }}>
        {QUOTES.filter((q) => !q.searchOnly).map((q) => { // 구리처럼 트렌드 검색으로만 보는 지표는 목록에서 뺀다
          const big = moveLabel(q.change, q.dailyStd) === '큰 움직임';
          const warn = isWarnLevel(q.id, q.value, q.change);
          return (
            <Link key={q.id} href={`/indicator/${q.id}`} className="quote">
              <span style={{ display: 'flex', gap: 6, alignItems: 'center', minWidth: 0 }}>
                <span style={{ fontSize: 15, fontWeight: 500 }}>{q.name}</span>
                {warn ? <span className="tag warn">조금 불안</span> : big && <span className="tag">큰 움직임</span>}
              </span>
              <span className="v">{num(q.value, quoteDigits(q.id, q.unit))}{q.unit ?? ''}</span>
              <span className="sub">{withDay(q.note ?? `한 달 ${pct(q.m1)}, 1년 ${pct(q.y1, 0)}`, q.date, d.asOf, q.change)}</span>
              <Signed v={q.change} text={q.changeText ?? pct(q.change)} className="c" />
            </Link>
          );
        })}
        <div className="muted" style={{ padding: '8px 0 10px', borderTop: '1px solid var(--line)' }}>{changeNote(QUOTES.filter((q) => !q.searchOnly && q.change != null).map((q) => quoteDay(q.date, d.asOf)), d.asOf, nowMs)} 평소의 2배 넘게 움직이면 표시.</div>
      </section>
      {AI.market && (
        <section className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}><h2>그래서 시장은</h2><span className="sub">AI 해석</span></div>
          <div style={{ marginTop: 12 }}>
            <Read title="미국" text={AI.market.us} />
            <Read title="한국" text={AI.market.kr} />
          </div>
          <div className="muted" style={{ marginTop: 10 }}>지표·신호등·뉴스 기준, {AI.generatedAt?.slice(5, 16).replace('-', '.').replace('T', ' ')} 작성</div>
        </section>
      )}
      {AI.news && AI.news.length ? <HotNews news={AI.news} /> : (
        <section className="card">
          <h2>{W.news}</h2>
          {NEWS.map((n) => (
            <div key={n.title} className="row" style={{ fontSize: 14 }}>{n.title} <span className="sub">{n.where}</span></div>
          ))}
        </section>
      )}
      </>}
      <TabBar on="market" />
    </main>
  );
}
