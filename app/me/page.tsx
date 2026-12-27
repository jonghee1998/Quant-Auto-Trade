import Link from 'next/link';
import { cookies } from 'next/headers';
import { Back, TabBar } from '../../components/ui';
import LogoutButton from '../../components/account/LogoutButton';
import { isAdminLoginId } from '../../lib/auth/core';
import { listFavorites, readSession } from '../../lib/auth/store';

export const dynamic = 'force-dynamic';
export const metadata = { title: '내 정보 · Quant Auto Trade' };

/** 내 정보: 로그인한 사람만의 화면(지금은 관심 종목 수, 나중에 개인 실험 결과). 탭이 아니라 시장·투자 화면 오른쪽 위 아이콘으로 들어온다. */
export default async function Me() {
  const cookie = (await cookies()).toString();
  let user: { loginId: string; count: number; admin: boolean } | null = null;
  let down = false;
  try {
    const s = await readSession(cookie);
    if (s) user = { loginId: s.loginId, count: (await listFavorites(s.userId)).length, admin: isAdminLoginId(s.loginId) };
  } catch {
    down = true; // DB 설정이 없거나 잠시 못 읽음
  }
  return (
    <main className="page">
      <Back href="/" label="시장" />
      <div className="head" style={{ paddingTop: 0 }}><h1>내 정보</h1></div>
      {user ? (
        <section className="card">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}><h2>{user.loginId}</h2>{user.admin && <span className="tag ok">관리자</span>}</div>
          <div className="row"><span>관심 종목</span><Link href="/trend" className="sub">{user.count}개 ›</Link></div>
          <p className="sub" style={{ lineHeight: 1.55, marginTop: 10 }}>
            관심 종목(☆)은 이 계정에 저장돼 어느 기기에서나 같게 보여요. 즐겨찾기한 종목의 주요 사건은 다음 날부터 붙어요.
          </p>
          {user.admin && <Link href="/admin" className="btn" style={{ display: 'block', textAlign: 'center', lineHeight: '40px', marginTop: 12 }}>관리자 화면</Link>}
          <LogoutButton />
        </section>
      ) : (
        <section className="card">
          <h2>로그인하지 않았어요</h2>
          <p className="sub" style={{ lineHeight: 1.6, marginTop: 6 }}>
            {down ? '지금은 로그인을 쓸 수 없어요. 조금 뒤에 다시 열어 주세요.'
              : '로그인하면 관심 종목(☆)이 계정에 저장돼 어느 기기에서나 같게 보여요. 로그인하지 않아도 시세·지표·뉴스는 모두 볼 수 있어요.'}
          </p>
          {!down && (
            <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
              <Link href="/login" className="btn" style={{ flex: 1, textAlign: 'center', lineHeight: '40px' }}>로그인</Link>
              <Link href="/signup" className="btn ghost" style={{ flex: 1, textAlign: 'center', lineHeight: '38px' }}>가입하기</Link>
            </div>
          )}
        </section>
      )}
      <TabBar />
    </main>
  );
}
