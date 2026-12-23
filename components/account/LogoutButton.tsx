'use client';
import { useState } from 'react';
import { clearWatch } from '../../lib/watch';

/** 로그아웃: 세션을 지우고 이 기기의 관심 종목 목록도 비운다(계정에는 남아 있음). */
export default function LogoutButton() {
  const [busy, setBusy] = useState(false);
  return (
    <button type="button" className="btn ghost" disabled={busy} style={{ width: '100%', marginTop: 12 }}
      onClick={async () => {
        setBusy(true);
        try {
          await fetch('/api/auth/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        } finally {
          clearWatch();
          window.location.assign('/me');
        }
      }}>
      {busy ? '로그아웃하는 중…' : '로그아웃'}
    </button>
  );
}
