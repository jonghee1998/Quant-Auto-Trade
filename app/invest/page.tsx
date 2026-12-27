import type { ReactNode } from 'react';
import Link from 'next/link';
import { Planned, TabBar } from '../../components/ui';
import AccountLink from '../../components/AccountLink';
import { getTrackRecord } from '../../lib/labRecord';
import { TRACK_EXPS, mergeExps, trackTally } from '../../lib/labTracks';

export const dynamic = 'force-dynamic'; // 배포 때 만든 화면을 재사용하지 않고 요청마다 DB에서 읽는다

const INTRO = '한국·미국 ETF·주식 중 그 시점에 맞는 자산을 골라 S&P 500 Buy & Hold보다 나은 전략을 찾아요. 못 찾으면 S&P 500 보유가 기본이에요.';
const FLOW = '검증 흐름: 탐색 → 검증(OOS) → 실전 검증';
const LIVE ='통과 전략은 실시간 모의매매 6개월 후 실제 투입';
const TAX_SUB = '전략 수익과 S&P 500 비교 모두 같은 일반 계좌 기준으로 세금·수수료·환전 비용을 빼고 판정해요.';
const TAX_ROWS: [string, string[]][] = [
  ['계좌', ['일반 계좌(위탁계좌) 하나', '한국·미국 주식·ETF 모두 거래']],
  ['국내 주식', ['매매차익 비과세(대주주 제외)', '매도 시 증권거래세', '배당 15.4%']],
  ['국내 ETF', ['국내 주식형: 매매차익 비과세', '해외·채권형 등: 매매차익 15.4%', '분배금 15.4%']],
  ['미국 자산', ['연 이익에서 250만 원 공제 후 22%', '다음 해 5월 신고, 손실 이월 없음', '배당 원천징수 15%']],
  ['금융소득', ['이자·배당 연 2,000만 원 초과 시', '종합과세']],
  ['수수료·환전', ['증권사 요율 확인 전 임시값', '매매 0.05%, 환전 0.1%']],
];

const NW = /(S&P 500|Buy & Hold|250만 원|2,000만 원|22%|15\.4%|15%|0\.05%|0\.1%)/g;
/** 짧은 묶음만 줄바꿈 금지로 감싼다. */
function nw(s: string): ReactNode[] {
  return s.split(NW).map((p, i) => (i % 2 ? <span key={i} style={{ whiteSpace: 'nowrap' }}>{p}</span> : p));
}

const KV_ROW = { display: 'grid', gridTemplateColumns: '76px minmax(0,1fr)', columnGap: 10, padding: '9px 0', borderBottom: '1px solid var(--line)' } as const;
const NUM = { textAlign: 'right' } as const;

export default async function InvestPage() {
  const exps = mergeExps(await getTrackRecord());
  const { rows, total } = trackTally(exps ?? TRACK_EXPS); // 못 읽었으면(null) 손으로 적은 줄의 통과 수만 보인다
  const shown = (v: number) => (exps ? v : '–');
  const passed = trackTally(TRACK_EXPS).total.passed;
  return (
    <main className="page" style={{ wordBreak: 'keep-all', overflowWrap: 'anywhere' }}>
      <div className="head" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}><h1>투자</h1><AccountLink /></div>
        <p className="sub" style={{ margin: '6px 0 0' }}>{nw(INTRO)}</p>
      </div>

      <section className="card dark">
        <div className="sub">지금 기본 전략</div>
        <p className="lead" style={{ margin: '4px 0 0', fontSize: 19, fontWeight: 600, letterSpacing: '-0.01em' }}>{nw('S&P 500 보유 + 자동 적립')}</p>
        <p className="sub" style={{ marginTop: 8, lineHeight: 1.55 }}>
          {passed > 0
            ? `4개 트랙에서 통과한 전략 ${passed}개, 실시간 모의매매 중이에요. 주문은 꺼져 있어요.`
            : '4개 트랙에서 통과한 전략은 아직 없어요. 주문은 꺼져 있어요.'}
        </p>
      </section>

      <Link href="/lab" className="card" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10 }}>
          <h2>실험실</h2><span className="sub" style={{ whiteSpace: 'nowrap' }}>트랙별 현황 ›</span>
        </div>
        <table style={{ width: '100%', marginTop: 10, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="sub">
              <th style={{ textAlign: 'left', fontWeight: 500, padding: '4px 0' }}>트랙</th>
              {['시도', '유망', '통과'].map((h) => <th key={h} style={{ ...NUM, fontWeight: 500 }}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.track} style={{ borderTop: '1px solid var(--line)' }}>
                <td style={{ padding: '8px 0' }}>{r.name}</td>
                {[shown(r.tries), shown(r.promising), r.passed].map((v, i) => <td key={i} style={NUM}>{v}</td>)}
              </tr>
            ))}
            <tr style={{ borderTop: '1px solid var(--line)', fontWeight: 700 }}>
              <td style={{ padding: '8px 0' }}>합계</td>
              <td style={NUM}>{shown(total.tries)}</td>
              <td style={NUM}>{shown(total.promising)}</td>
              <td style={NUM}>{total.passed}</td>
            </tr>
          </tbody>
        </table>
        {!exps && <div className="sub" style={{ marginTop: 6 }}>실험 기록을 확인하지 못했어요.</div>}
        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line)' }}>
          <div className="sub">{FLOW}</div>
          <div className="sub" style={{ marginTop: 2 }}>{LIVE}</div>
        </div>
      </Link>

      <Planned title="백테스트" note="통과 전략의 세후 수익, 최악 손실, 회복 기간을 보여줘요." />
      <Planned title="모의매매·실제 투자" note="통과 전략은 실시간 모의매매 6개월 기록을 먼저 보여줘요. 실제 주문은 기본으로 꺼져 있어요." />

      <section className="card">
        <h2>세금과 수수료</h2>
        <div className="sub" style={{ marginTop: 2 }}>{nw(TAX_SUB)}</div>
        <div style={{ marginTop: 6 }}>
          {TAX_ROWS.map(([k, lines], i) => (
            <div key={k} style={{ ...KV_ROW, borderBottom: i === TAX_ROWS.length - 1 ? 0 : KV_ROW.borderBottom }}>
              <div className="sub" style={{ whiteSpace: 'nowrap' }}>{k}</div>
              <div style={{ fontSize: 14, lineHeight: 1.5, textAlign: 'left' }}>
                {lines.map((l) => <div key={l}>{nw(l)}</div>)}
              </div>
            </div>
          ))}
        </div>
      </section>
      <TabBar on="invest" />
    </main>
  );
}
