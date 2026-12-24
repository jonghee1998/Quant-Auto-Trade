import AuthForm from '../../components/account/AuthForms';
import { Back } from '../../components/ui';

export const metadata = { title: '로그인 · Quant Auto Trade' };

export default async function Page({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
  const sp = await searchParams;
  const next = Array.isArray(sp.next) ? sp.next[0] : sp.next;
  return (
    <main className="page">
      <Back href="/me" label="내 정보" />
      <AuthForm mode="login" next={next} />
    </main>
  );
}
