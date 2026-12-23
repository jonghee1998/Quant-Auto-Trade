'use client';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { isAccount, readWatch, WATCH_EVENT } from '../lib/watch';
import { watchHint } from '../lib/watchHint';

/** 종목 화면 ☆ 아래 안내: 방금 ★을 켰을 때만 '내일부터 주요 사건이 붙어요'(로그인 안 했으면 로그인 안내). */
export default function WatchHint({ id }: { id: string }) {
  const [msg, setMsg] = useState<ReturnType<typeof watchHint>>(null);
  const was = useRef<boolean | null>(null);
  useEffect(() => {
    const sync = () => {
      const on = readWatch().includes(id);
      if (was.current !== null) setMsg(watchHint(was.current, on, isAccount()));
      was.current = on;
    };
    sync();
    window.addEventListener(WATCH_EVENT, sync);
    return () => window.removeEventListener(WATCH_EVENT, sync);
  }, [id]);
  if (!msg) return null;
  return (
    <div className="sub" role="status" style={{ marginTop: 4, lineHeight: 1.5 }}>
      {msg.text}{msg.login && <> <Link href="/login" style={{ textDecoration: 'underline' }}>로그인</Link></>}
    </div>
  );
}
