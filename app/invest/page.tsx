import Link from 'next/link';
import { Planned, TabBar } from '../../components/ui';
import AccountLink from '../../components/AccountLink';
import LabMatrix from '../../components/LabMatrix';
import { ROUNDS, labTally, labTrials, roundLabel } from '../../lib/labRounds';

export default function InvestPage() {
  const t = labTally();
  return (
    <main className="page">
      <div className="head" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}><h1>투자</h1><AccountLink /></div>
        <p className="sub" style={{ margin: '6px 0 0' }}>국내 상장 ETF로 S&amp;P 500 원화 보유보다 나은 규칙을 찾아요. 못 찾으면 S&amp;P 500 보유가 기본이에요.</p>
      </div>
      <section className="card dark">
        <div className="sub">지금 기본 전략</div>
        <p className="lead" style={{ margin: '4px 0 0', fontSize: 19, fontWeight: 600, letterSpacing: '-0.01em' }}>S&amp;P 500 보유 + 자동 적립</p>
        <p className="sub" style={{ marginTop: 8, lineHeight: 1.55 }}>
          누적 시도 {labTrials()}번 중 이보다 나은 규칙은 {t.count.후보 ? `${t.count.후보}개예요` : '아직 없어요'}. 주문은 꺼져 있어요.
        </p>
      </section>
      <Link href="/lab" className="card" style={{ display: 'block' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <h2>실험실</h2><span className="sub">{roundLabel(ROUNDS[0])}까지 보기</span>
        </div>
        <div style={{ marginTop: 10 }}><LabMatrix light /></div>
        <div className="sub" style={{ marginTop: 8 }}>칸 하나가 결과를 적어 둔 실험 하나. 후보 {t.count.후보}, 보류 {t.count.보류}, 탈락 {t.count.탈락}</div>
        <p style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line)', fontSize: 14, lineHeight: 1.55 }}>
          <span className="b">최근 {roundLabel(ROUNDS[0])}</span> {ROUNDS[0].conclusion}
        </p>
      </Link>
      <Planned title="백테스트" note="후보 전략의 세후 수익, 최악 손실, 회복 기간을 보여줘요." />
      <Planned title="모의투자·실제 투자" note="실제 투자는 기본으로 꺼져 있어요. 켜기 전에는 모의투자 기록을 보여줘요." />
      <section className="card">
        <h2>세금과 수수료</h2>
        <div className="sub" style={{ marginTop: 2 }}>아래는 미국 상장 ETF·주식을 원화로 환전해 살 때의 세금이에요. 실험 판정은 사고팔 때 세금이 없는 연금저축류 계좌 기준이고, 계좌는 전략이 나온 뒤 정해요.</div>
        <dl className="kv" style={{ margin: '10px 0 0', fontSize: 14, lineHeight: 1.55 }}>
          <dt>수익 세금</dt><dd>연 이익에서 250만 원을 빼고 22%. 다음 해 5월 신고, 손실 이월 없음.</dd>
          <dt>배당</dt><dd>15%를 떼고 들어와요.</dd>
          <dt>수수료·환전</dt><dd>증권사 요율 확인 전까지 임시값 0.05%, 0.1%.</dd>
        </dl>
      </section>
      <TabBar on="invest" />
    </main>
  );
}
