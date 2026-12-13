import Link from 'next/link';
import { cookies } from 'next/headers';
import { notFound } from 'next/navigation';
import ResetButton from '../../components/admin/ResetButton';
import { GROUP_NAME, daysLeft, itemLink, kstShort } from '../../lib/adminView';
import { isAdminLoginId } from '../../lib/auth/core';
import { adminEvents, adminPopular, adminUsers, readSession } from '../../lib/auth/store';

export const dynamic = 'force-dynamic';
export const metadata = { title: '관리자 · Quant Auto Trade', robots: { index: false } };

/** 관리자 화면: ADMIN_LOGIN_IDS에 적은 아이디로 로그인했을 때만. 아니면 없는 페이지 화면과 같다(앱 전체 loading.tsx로 스트리밍되어 상태 코드는 200, 본문만 'not found'). */
export default async function Admin() {
  let session = null;
  try {
    session = await readSession((await cookies()).toString());
  } catch {
    notFound();
  }
  if (!session || !isAdminLoginId(session.loginId)) notFound();
  const [users, popular, ev] = await Promise.all([adminUsers(), adminPopular(), adminEvents()]);
  const left = daysLeft(ev.backlog, ev.cap);
  return (
    <main className="page">
      <Link href="/me" className="back">‹ 내 정보</Link>
      <div className="head" style={{ paddingTop: 0 }}><h1>관리자</h1></div>

      <section className="card">
        <h2>회원 {users.total}명</h2>
        <div className="sub" style={{ marginTop: 2 }}>최근 가입 순 · 시각은 한국 시간</div>
        {users.users.map((u) => (
          <div key={u.loginId} className="row" style={{ display: 'block' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <span className="b" style={{ fontSize: 14 }}>{u.loginId}</span>
              <span className="sub">관심 {u.favorites}개</span>
            </div>
            <div className="sub" style={{ marginTop: 2 }}>가입 {kstShort(u.createdAt)} · 마지막 로그인 {kstShort(u.lastLoginAt)}</div>
            <ResetButton loginId={u.loginId} />
          </div>
        ))}
        {users.users.length === 0 && <div className="sub" style={{ marginTop: 6 }}>아직 가입한 사람이 없어요.</div>}
        <div className="sub" style={{ marginTop: 8, lineHeight: 1.5 }}>
          비밀번호 재설정은 새 복구 코드를 만들어요. 그 코드를 회원에게 전하면 회원이 비밀번호 다시 정하기 화면에서 새 비밀번호를 정해요.
        </div>
      </section>

      <section className="card">
        <h2>주요 사건 찾기</h2>
        {ev.day ? (
          <>
            <div className="sub" style={{ marginTop: 2 }}>{kstShort(ev.day)} 아침 브리프 기준 · 하루 {ev.cap}건까지</div>
            <div className="row"><span>그날 찾은 사건</span><span className="b">{ev.asked}건</span></div>
            <div className="row"><span>이유를 찾음 · 못 찾음</span><span>{ev.foundDay} · {ev.noneDay}</span></div>
            <div className="row"><span>아직 남은 사건</span><span className="b">{ev.backlog}건{left ? ` (약 ${left}일)` : ''}</span></div>
            {Object.keys(ev.byGroup).length > 0 && (
              <div className="sub" style={{ marginTop: 6, lineHeight: 1.6 }}>
                남은 것(그날 찾은 것 포함): {Object.entries(ev.byGroup).map(([g, n]) => `${GROUP_NAME[g] ?? g} ${n}`).join(' · ')}
              </div>
            )}
            <div className="sub" style={{ marginTop: 4 }}>지금까지 설명 {ev.foundAll}건 · 못 찾음 {ev.noneAll}건</div>
          </>
        ) : (
          <div className="sub" style={{ marginTop: 6, lineHeight: 1.5 }}>아직 기록이 없어요. 다음 아침 브리프부터 채워져요.</div>
        )}
      </section>

      <section className="card">
        <h2>많이 즐겨찾기한 종목</h2>
        {popular.map((p) => {
          const l = itemLink(p.item);
          return (
            <Link key={p.item} href={l.href} className="row">
              <span style={{ flex: 1 }}>{l.code} <span className="sub">{p.item.split(':')[0]}</span></span>
              <span className="b">{p.n}명</span>
            </Link>
          );
        })}
        {popular.length === 0 && <div className="sub" style={{ marginTop: 6 }}>아직 즐겨찾기한 종목이 없어요.</div>}
      </section>
    </main>
  );
}
