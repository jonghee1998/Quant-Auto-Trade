'use client';
import { useState } from 'react';

const SM = { height: 32, padding: '0 12px', fontSize: 13, marginTop: 6 } as const;

/** 관리자: 회원 한 명의 복구 코드를 새로 만든다. 코드는 이 화면에 한 번만 보이고, 회원은 /recover에서 그 코드로 비밀번호를 다시 정한다. */
export default function ResetButton({ loginId }: { loginId: string }) {
  const [state, setState] = useState<'idle' | 'ask' | 'busy'>('idle');
  const [code, setCode] = useState('');
  const [err, setErr] = useState('');
  if (code) {
    return (
      <div className="sub" style={{ marginTop: 6, lineHeight: 1.55 }}>
        새 복구 코드 <b style={{ userSelect: 'all', fontSize: 16, letterSpacing: '.05em', fontVariantNumeric: 'tabular-nums' }}>{code}</b><br />
        이 코드를 {loginId}님께 전해 주세요. 비밀번호 다시 정하기 화면에서 쓰면 돼요. 이 화면을 닫으면 다시 볼 수 없어요.
      </div>
    );
  }
  if (state === 'idle') {
    return <button type="button" className="btn ghost" style={SM} onClick={() => setState('ask')}>비밀번호 재설정</button>;
  }
  return (
    <div className="sub" style={{ marginTop: 6, lineHeight: 1.55 }}>
      {loginId}님의 새 복구 코드를 만들까요? 지금 쓰던 복구 코드는 못 쓰게 되고, 모든 기기에서 로그아웃돼요.
      <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
        <button type="button" className="btn" style={SM} disabled={state === 'busy'} onClick={async () => {
          setState('busy'); setErr('');
          try {
            const res = await fetch('/api/admin/reset', {
              method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ loginId }),
            });
            const body = await res.json().catch(() => ({}));
            if (res.ok && typeof body.recoveryCode === 'string') setCode(body.recoveryCode);
            else { setErr(typeof body.error === 'string' ? body.error : '만들지 못했어요.'); setState('ask'); }
          } catch {
            setErr('연결이 끊겼어요. 다시 해 주세요.'); setState('ask');
          }
        }}>{state === 'busy' ? '만드는 중…' : '새 코드 만들기'}</button>
        <button type="button" className="btn ghost" style={SM} onClick={() => setState('idle')}>그만두기</button>
      </div>
      {err && <div style={{ marginTop: 4, color: 'var(--up)' }}>{err}</div>}
    </div>
  );
}
