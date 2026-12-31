import Link from 'next/link';
import { Connecting, Planned, TabBar, MarketSeg, StaleNote } from '../../components/ui';
import { briefState, staleNote } from '../../lib/briefAge';
import AccountLink from '../../components/AccountLink';
import WatchList from './WatchList';
import { getMarket } from '../../lib/source';
import { getNoteRows, linesOf } from '../../lib/notes';
import TrendList from './TrendList';
import { findQuotes } from '../../lib/trend';

export const dynamic = 'force-dynamic'; // 배포 때 만든 화면을 재사용하지 않고 요청마다 DB에서 읽는다

export default async function Trend({ searchParams }: { searchParams: Promise<{ q?: string }> }) {
  const { q = '' } = await searchParams;
  const [d, rows] = await Promise.all([getMarket(), getNoteRows()]);     // rows: 종목 설명 줄(못 읽으면 null → 글 없이 그린다)
  const lines = linesOf(rows);
  const query = q.trim().toLowerCase().slice(0, 40);
  const found = query ? d.universe.filter((u) => u.name.toLowerCase().includes(query) || u.code.toLowerCase().includes(query)).slice(0, 20) : [];
  const foundQ = findQuotes(d.quotes, query); // 시장 지표도 찾는다
  const state = briefState(d.asOf, d.gap, Date.now());
  return (
    <main className="page">
      <div className="head"><h1>시장</h1><div className="headr"><Link href="/data" className="sub">{d.asOf} 기준</Link><AccountLink /></div></div>
      <MarketSeg on="trend" />
      {!d.sample && <StaleNote text={staleNote(state, d.asOf)} />}
      {!d.sample && <WatchList universe={d.universe} lines={lines} quotes={d.quotes} />}
      <Planned title="이번 달 데이터가 고른 것" note="검증을 통과한 전략이 생기면 그 전략이 고른 종목과 이유가 떠요." />
      {d.sample ? <Connecting reason={d.sampleReason} /> : <TrendList universe={d.universe} bench={d.bench} coverage={d.coverage} rows={rows} notes={d.notes} nowMs={Date.now()} />}
      <form action="/trend" style={{ margin: '12px 16px 0' }}>
        <input type="search" name="q" defaultValue={q} placeholder="종목·지표 이름이나 코드로 찾기" aria-label="종목·지표 검색" />
      </form>
      {query && (
        <section className="card">
          <h2>‘{q}’ 찾기 결과 {found.length + foundQ.length}개</h2>
          {found.length + foundQ.length === 0 && <div className="sub" style={{ marginTop: 6 }}>목록에 없어요. 한국은 거래대금 상위, 미국은 대표 종목만 있고, 지표는 시장 화면에 있는 것만 찾아요.</div>}
          {foundQ.map((x) => (
            <Link key={'Q:' + x.id} href={`/indicator/${x.id}`} className="row">
              <span style={{ fontSize: 14 }}>{x.name} <span className="sub">지표</span></span>
              <span className="sub">›</span>
            </Link>
          ))}
          {found.map((u) => (
            <Link key={u.market + u.code} href={`/stock/${u.code}?m=${u.market}`} className="row">
              <span style={{ fontSize: 14 }}>{u.name} <span className="sub">{u.code} · {u.market === 'KR' ? '한국' : u.market === 'W' ? '나라별' : '미국'}</span></span>
              <span className="sub">›</span>
            </Link>
          ))}
        </section>
      )}
      <TabBar on="market" />
    </main>
  );
}
