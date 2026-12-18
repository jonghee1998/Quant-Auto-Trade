import Link from 'next/link';
import { sentences, tone, type Num } from '../lib/format';

/** 아직 만들지 않은 영역. 가짜 숫자 대신 무엇이 들어올지만 적는다. */
export function Planned({ title, note }: { title: string; note: string }) {
  return (
    <section className="card planned">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2>{title}</h2><span className="tag">개발 예정</span>
      </div>
      <div className="sub" style={{ marginTop: 4, lineHeight: 1.5 }}>{note}</div>
    </section>
  );
}

/** 데이터를 못 읽었을 때. */
export function Connecting({ reason }: { reason?: string }) {
  return (
    <section className="card planned">
      <h2>데이터 연결 중</h2>
      <div className="sub" style={{ marginTop: 4 }}>{reason ? `${reason}. ` : ''}매일 14:37(한국시간) 수집 뒤 채워져요</div>
    </section>
  );
}

/** 아래 탭은 시장·투자 두 칸. 내 정보는 탭이 아니라 화면 오른쪽 위 사람 아이콘(AccountLink)으로 간다. */
export const TABS = [
  { key: 'market', href: '/', label: '시장' },
  { key: 'invest', href: '/invest', label: '투자' },
] as const;

export function TabBar({ on }: { on?: (typeof TABS)[number]['key'] }) {
  return (
    <nav className="tabbar" aria-label="주요 탭">
      <div>
        {TABS.map((t) => <Link key={t.key} href={t.href} className={on === t.key ? 'on' : ''}>{t.label}</Link>)}
      </div>
    </nav>
  );
}

/** 오른쪽 위 내 정보 아이콘. 로그인 여부와 관계없이 /me로 간다(로그아웃이면 그 화면에 로그인·가입 버튼이 있다). */
export function AccountLink() {
  return (
    <Link href="/me" className="acct" aria-label="내 정보" title="내 정보">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
        <circle cx="12" cy="8" r="4" />
        <path d="M4 20c1.5-3.5 4.5-5 8-5s6.5 1.5 8 5" />
      </svg>
    </Link>
  );
}

export function MarketSeg({ on }: { on: 'today' | 'trend' }) {
  return (
    <div className="seg">
      <Link href="/" className={on === 'today' ? 'on' : ''}>오늘</Link>
      <Link href="/trend" className={on === 'trend' ? 'on' : ''}>트렌드</Link>
    </div>
  );
}

export function Signed({ v, text, className = '' }: { v: Num; text: string; className?: string }) {
  return <span className={`${tone(v)} ${className}`}>{text}</span>;
}

export function Back({ href, label }: { href: string; label: string }) {
  return <Link href={href} className="back">‹ {label}</Link>;
}

/** AI가 쓴 긴 글을 한눈에: 첫 문장은 크게, 나머지 문장은 한 줄씩. */
export function Read({ title, text }: { title?: string; text: string }) {
  const [first, ...rest] = sentences(text);
  return (
    <div className="read">
      {title && <h3>{title}</h3>}
      <p className="first">{first}</p>
      {rest.length > 0 && <ul>{rest.map((x) => <li key={x}>{x}</li>)}</ul>}
    </div>
  );
}

export function TermsLink() {
  return (
    <Link href="/terms" className="card golink">
      <span><span style={{ fontSize: 14, fontWeight: 500 }}>용어 풀이</span><br /><span className="sub">200일 평균선, 베타, PER 같은 말을 쉽게 풀었어요</span></span>
      <span className="chev" aria-hidden="true">›</span>
    </Link>
  );
}
