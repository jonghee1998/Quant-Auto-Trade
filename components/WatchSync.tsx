'use client';
import { useEffect } from 'react';
import { syncWatch } from '../lib/watch';

/** 화면을 처음 열 때 한 번 관심 종목을 계정과 맞춘다(로그인 안 했으면 아무것도 안 함). 화면에는 아무것도 그리지 않는다. */
export default function WatchSync() {
  useEffect(() => {
    void syncWatch();
  }, []);
  return null;
}
