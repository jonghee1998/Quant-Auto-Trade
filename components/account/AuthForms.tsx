'use client';
// 로그인·가입·비밀번호 다시 정하기 화면. 비밀번호는 이 브라우저에서 열쇠로 늘려 보내고 원문은 보내지 않는다(lib/auth/kdf.ts).
import { useState } from 'react';
import Link from 'next/link';
import { deriveKey, newSalt } from '../../lib/auth/kdf';
import { KDF_ITER, LOGIN_ID_RE, PASSWORD_MAX, PASSWORD_MIN, safeNext } from '../../lib/auth/shared';

type Mode = 'login' | 'signup' | 'recover';

async function post(path: string, body: unknown): Promise<{ ok: boolean; data: Record<string, unknown> }> {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let data: Record<string, unknown> = {};
  try {
    data = await r.json();
  } catch {
    /* 본문 없음 */
  }
  return { ok: r.ok, data };
}

/** 가입·다시 정하기 비밀번호 검사(서버는 비밀번호 원문을 받지 않아 여기서만 검사한다). */
export function checkPassword(pw: string, pw2: string): string | null {
  if (pw.length < PASSWORD_MIN) return `비밀번호는 ${PASSWORD_MIN}자 이상이어야 해요.`;
  if (pw.length > PASSWORD_MAX) return `비밀번호는 ${PASSWORD_MAX}자까지 쓸 수 있어요.`;
  if (pw !== pw2) return '두 비밀번호가 달라요.';
  return null;
}

const withNext = (path: string, next: string) => (next === '/' ? path : `${path}?next=${encodeURIComponent(next)}`);
const FAIL = '잠시 문제가 생겼어요. 조금 뒤에 다시 해 주세요.';

export default function AuthForm({ mode, next: rawNext }: { mode: Mode; next?: string }) {
  const next = safeNext(rawNext);
  const [loginId, setLoginId] = useState('');
  const [pw, setPw] = useState('');
  const [pw2, setPw2] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [newCode, setNewCode] = useState('');

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    const id = loginId.trim().toLowerCase();
    if (!id) return setError('아이디를 입력해 주세요.');
    if (mode !== 'login') {
      if (!LOGIN_ID_RE.test(id)) return setError('아이디는 영문 소문자와 숫자로 4~20자예요.');
      const bad = checkPassword(pw, pw2);
      if (bad) return setError(bad);
    } else if (!pw) return setError('비밀번호를 입력해 주세요.');
    if (mode === 'recover' && !code.trim()) return setError('복구 코드를 입력해 주세요.');
    setBusy(true);
    try {
      if (mode === 'login') {
        const s = await post('/api/auth/salt', { loginId: id });
        if (!s.ok) throw new Error(String(s.data.error ?? FAIL));
        const key = await deriveKey(pw, String(s.data.salt), Number(s.data.iter));
        const r = await post('/api/auth/login', { loginId: id, key });
        if (!r.ok) throw new Error(String(r.data.error ?? FAIL));
        window.location.assign(next); // 새로 열어 화면 전체가 로그인 상태로 그려지게
        return;
      }
      const salt = newSalt();
      const key = await deriveKey(pw, salt, KDF_ITER);
      const r = mode === 'signup'
        ? await post('/api/auth/signup', { loginId: id, salt, iter: KDF_ITER, key })
        : await post('/api/auth/recover', { loginId: id, recoveryCode: code, salt, iter: KDF_ITER, key });
      if (!r.ok) throw new Error(String(r.data.error ?? FAIL));
      setNewCode(String(r.data.recoveryCode ?? ''));
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : FAIL);
    } finally {
      setBusy(false);
    }
  }

  if (newCode) {
    return (
      <section className="card">
        <h2>{mode === 'signup' ? '가입했어요' : '비밀번호를 바꿨어요'}</h2>
        <p className="sub" style={{ lineHeight: 1.6, marginTop: 6 }}>
          비밀번호를 잊으면 아래 복구 코드로만 다시 정할 수 있어요. 지금 한 번만 보여 드리니 사진을 찍거나 메모해 두세요.
        </p>
        <div className="code" aria-label="복구 코드">{newCode}</div>
        <button type="button" className="btn" style={{ width: '100%', marginTop: 12 }} onClick={() => window.location.assign(next === '/' ? '/me' : next)}>
          적어 뒀어요
        </button>
      </section>
    );
  }

  const title = mode === 'login' ? '로그인' : mode === 'signup' ? '가입하기' : '비밀번호 다시 정하기';
  return (
    <form className="card auth" onSubmit={submit} noValidate>
      <h2>{title}</h2>
      {mode === 'signup' && <p className="sub" style={{ lineHeight: 1.55, marginTop: 4 }}>가입하면 관심 종목(☆)이 계정에 저장돼 어느 기기에서나 같게 보여요.</p>}
      {mode === 'recover' && <p className="sub" style={{ lineHeight: 1.55, marginTop: 4 }}>가입할 때 받은 복구 코드로 새 비밀번호를 정해요. 다른 기기의 로그인은 풀려요.</p>}
      <label>아이디
        <input type="text" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} value={loginId}
          onChange={(e) => setLoginId(e.target.value)} placeholder="영문 소문자·숫자 4~20자" maxLength={20} />
      </label>
      {mode === 'recover' && (
        <label>복구 코드
          <input type="text" autoComplete="off" autoCapitalize="characters" spellCheck={false} value={code}
            onChange={(e) => setCode(e.target.value)} placeholder="ABCD-EFGH-JKLM-NPQR" maxLength={24} />
        </label>
      )}
      <label>{mode === 'recover' ? '새 비밀번호' : '비밀번호'}
        <input type="password" name="password" autoComplete={mode === 'login' ? 'current-password' : 'new-password'} value={pw}
          onChange={(e) => setPw(e.target.value)} placeholder={mode === 'login' ? '' : `${PASSWORD_MIN}자 이상`} maxLength={PASSWORD_MAX} />
      </label>
      {mode !== 'login' && (
        <label>비밀번호 한 번 더
          <input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} maxLength={PASSWORD_MAX} />
        </label>
      )}
      {error && <p className="err" role="alert">{error}</p>}
      <button type="submit" className="btn" disabled={busy} style={{ width: '100%', marginTop: 14 }}>
        {busy ? '확인하는 중…' : title}
      </button>
      <div className="authlinks">
        {mode !== 'login' && <Link href={withNext('/login', next)}>로그인</Link>}
        {mode !== 'signup' && <Link href={withNext('/signup', next)}>가입하기</Link>}
        {mode !== 'recover' && <Link href={withNext('/recover', next)}>비밀번호를 잊었어요</Link>}
      </div>
    </form>
  );
}
