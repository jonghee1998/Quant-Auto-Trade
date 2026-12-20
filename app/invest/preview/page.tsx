import Link from 'next/link';
import type { ReactNode } from 'react';
import { Planned, TabBar } from '../../../components/ui';
import AccountLink from '../../../components/AccountLink';

// 시안: 화면에 보일 글은 모두 고정 글이다(데이터 연결 없음).
const TITLE = '투자';
const SUB_BEFORE = '한국·미국 ETF·주식 중 그 시점에 맞는 자산을 골라 ';
const SUB_AFTER = '보다 나은 전략을 찾아요. 못 찾으면 ';
const SUB_END = ' 보유가 기본이에요.';
const DEFAULT_LABEL = '지금 기본 전략';
const DEFAULT_NAME = 'S&P 500 보유 + 자동 적립';
const DEFAULT_NOTE = '4개 트랙에서 통과한 전략은 아직 없어요. 주문은 꺼져 있어요.';
const ROWS: [string, number, number, number][] = [
  ['룰 기반', 1, 1, 0],
  ['머신러닝', 0, 0, 0],
  ['딥러닝', 0, 0, 0],
  ['그 외', 0, 0, 0],
];
const TOTAL = ['합계', 1, 1, 0] as const;
const FLOW = '검증 흐름: 탐색 → 검증(OOS) → 실전 검증';
const FLOW_END = '통과 전략은 실시간 모의매매 6개월 후 실제 투입';

const nw = (s: string) => <span style={{ whiteSpace: 'nowrap' }}>{s}</span>;

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '76px minmax(0,1fr)', columnGap: 10, padding: '4px 0' }}>
      <span className="sub" style={{ whiteSpace: 'nowrap' }}>{label}</span>
      <span>{children}</span>
    </div>
  );
}

export default function InvestPreviewPage() {
  return (
    <main className="page" style={{ wordBreak: 'keep-all', overflowWrap: 'anywhere' }}>
      <div className="proto">시안이에요. 실제 화면에는 아직 넣지 않았어요.</div>
      <div className="head" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h1>{TITLE}</h1><AccountLink />
        </div>
        <p className="sub" style={{ margin: '6px 0 0' }}>
          {SUB_BEFORE}{nw('S&P 500')} {nw('Buy & Hold')}{SUB_AFTER}{nw('S&P 500')}{SUB_END}
        </p>
      </div>

      <section className="card dark">
        <div className="sub">{DEFAULT_LABEL}</div>
        <p className="lead" style={{ margin: '4px 0 0', fontSize: 19, fontWeight: 600, letterSpacing: '-0.01em' }}>{DEFAULT_NAME}</p>
        <p className="sub" style={{ marginTop: 8, lineHeight: 1.55 }}>{DEFAULT_NOTE}</p>
      </section>

      <Link href="/lab" className="card" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <h2>실험실</h2><span className="sub" style={{ whiteSpace: 'nowrap' }}>트랙별 현황 ›</span>
        </div>
        <table style={{ width: '100%', marginTop: 10, borderCollapse: 'collapse', fontSize: 14 }}>
          <thead>
            <tr className="sub">
              <th style={{ textAlign: 'left', fontWeight: 500, padding: '4px 0' }}>트랙</th>
              {['시도', '유망', '통과'].map((h) => <th key={h} style={{ textAlign: 'right', fontWeight: 500 }}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {ROWS.map(([name, a, b, c]) => (
              <tr key={name} style={{ borderTop: '1px solid var(--line)' }}>
                <td style={{ padding: '8px 0' }}>{name}</td>
                {[a, b, c].map((v, i) => <td key={i} style={{ textAlign: 'right' }}>{v}</td>)}
              </tr>
            ))}
            <tr style={{ borderTop: '1px solid var(--line)', fontWeight: 700 }}>
              <td style={{ padding: '8px 0' }}>{TOTAL[0]}</td>
              {[TOTAL[1], TOTAL[2], TOTAL[3]].map((v, i) => <td key={i} style={{ textAlign: 'right' }}>{v}</td>)}
            </tr>
          </tbody>
        </table>
        <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line)' }}>
          <div className="sub" style={{ lineHeight: 1.55 }}>{FLOW}</div>
          <div className="sub" style={{ lineHeight: 1.55 }}>{FLOW_END}</div>
        </div>
      </Link>

      <Planned title="백테스트" note="통과 전략의 세후 수익, 최악 손실, 회복 기간을 보여줘요." />
      <Planned title="모의매매·실제 투자" note="통과 전략은 실시간 모의매매 6개월 기록을 먼저 보여줘요. 실제 주문은 기본으로 꺼져 있어요." />

      <section className="card">
        <h2>세금과 수수료</h2>
        <div className="sub" style={{ marginTop: 2 }}>
          전략 수익과 {nw('S&P 500')} 비교 모두 세금·수수료·환전 비용을 빼고 판정해요.
        </div>
        <div style={{ marginTop: 10, fontSize: 14, lineHeight: 1.55 }}>
          <Row label="국내 자산">연금저축·ISA 계좌<br />계좌별 세금 규칙 반영</Row>
          <Row label="미국 자산">해외주식 계좌</Row>
          <Row label="해외 양도세">연 이익에서 {nw('250만 원')} 공제 후 {nw('22%')}<br />다음 해 5월 신고, 손실 이월 없음</Row>
          <Row label="미국 배당">원천징수 {nw('15%')}</Row>
          <Row label="수수료·환전">증권사 요율 확인 전 임시값<br />매매 {nw('0.05%')}, 환전 {nw('0.1%')}</Row>
        </div>
      </section>
      <TabBar on="invest" />
    </main>
  );
}
