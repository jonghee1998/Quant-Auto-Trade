import AuthForm from '../../components/account/AuthForms';
import { Back } from '../../components/ui';

export const metadata = { title: '비밀번호 다시 정하기 · Quant Auto Trade' };

export default async function Page({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
  const sp = await searchParams;
  const next = Array.isArray(sp.next) ? sp.next[0] : sp.next;
  return (
    <main className="page">
      <Back href="/me" label="내 정보" />
      <AuthForm mode="recover" next={next} />
    </main>
  );
}
