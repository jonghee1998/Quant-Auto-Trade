'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { ACCOUNT_EVENT, isAdmin } from '../lib/watch';

/**
 * 오른쪽 위 내 정보 아이콘. 로그인 여부와 관계없이 /me로 간다(로그아웃이면 그 화면에 로그인·가입 버튼이 있다).
 * 관리자 아이디로 로그인했으면 아이콘 오른쪽 위에 작은 점(.acct-admin)을 붙인다. 상태는 화면을 열 때 WatchSync가 알아낸다.
 */
export default function AccountLink() {
  const [admin, setAdmin] = useState(false);
  useEffect(() => {
    const read = () => setAdmin(isAdmin());
    read();
    window.addEventListener(ACCOUNT_EVENT, read);
    return () => window.removeEventListener(ACCOUNT_EVENT, read);
  }, []);
  const label = admin ? '내 정보 (관리자)' : '내 정보';
  return (
    <Link href="/me" className="acct" aria-label={label} title={label}>
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
        <circle cx="12" cy="8" r="4" />
        <path d="M4 20c1.5-3.5 4.5-5 8-5s6.5 1.5 8 5" />
      </svg>
      {admin && <span className="acct-admin" aria-hidden="true" />}
    </Link>
  );
}
