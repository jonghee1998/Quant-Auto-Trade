// 화면 DB 읽기 공유 캐시: 작업자 메모리(memo) → Cloudflare Workers 캐시(caches.default) → DB 순서로 읽는다.
// 바인딩·배포 설정이 필요 없다. caches.default가 없는 곳(로컬·테스트·Node)에서는 메모리 → DB로 바로 읽는다.
// 모든 방문자가 같이 쓰는 저장소다. 누구에게나 같은 공용 시장 데이터(종목 설명 글 포함)만 넣는다(로그인·관심 종목·관리자·상황판 값 금지).
import { memo } from './memo';

/** DB에서 읽은 지 이 시간이 지나면 다시 읽는다(메모리에 머문 시간까지 합쳐서). */
export const SHARED_TTL_MS = 600_000;

// 담는 값의 타입(MarketData·Detail·EventData·Filing)을 바꾸면 SHAPE를 올린다 — 배포 직후 옛 모양이 새 화면에 섞이지 않게.
const SHAPE = 'v4';
const cacheUrl = (key: string) => `http://cache.local/quant-auto-trade/${SHAPE}/${encodeURIComponent(key)}`;

type Stamped<T> = { at: number; value: T };
type EdgeCache = { match(url: string): Promise<Response | undefined>; put(url: string, res: Response): Promise<void> };

const edgeCache = () => (globalThis as unknown as { caches?: { default?: EdgeCache } }).caches?.default;
const logFail = (what: string, e: unknown) => console.error(`edgeCache: ${what} 실패`, e instanceof Error ? e.name : 'unknown');

/** 기한 안의 온전한 값만 돌려준다. 없음·깨짐·기한 지남·캐시 오류는 모두 undefined(→ DB에서 읽는다). */
async function readEdge<T>(key: string, keep: (v: T) => boolean, now: () => number): Promise<Stamped<T> | undefined> {
  try {
    const res = await edgeCache()?.match(cacheUrl(key));
    if (!res) return undefined;
    const s = (await res.json()) as Partial<Stamped<T>> | null;
    if (typeof s?.at !== 'number' || s.value === undefined || !keep(s.value)) return undefined;
    const age = now() - s.at;
    return age >= 0 && age < SHARED_TTL_MS ? { at: s.at, value: s.value } : undefined;
  } catch (e) {
    logFail('읽기', e);
    return undefined;
  }
}

async function writeEdge<T>(key: string, s: Stamped<T>): Promise<void> {
  try {
    await edgeCache()?.put(cacheUrl(key), new Response(JSON.stringify(s), {
      headers: { 'content-type': 'application/json', 'cache-control': `public, max-age=${SHARED_TTL_MS / 1000}` },
    }));
  } catch (e) {
    logFail('쓰기', e);
  }
}

/** key(쿼리 이름+인자)의 값을 메모리(memoMs) → 공유 캐시(10분) → load() 순서로 읽는다. keep(value)가 false면(실패·빈 값) 어디에도 담지 않는다. */
export async function shared<T>(key: string, memoMs: number, load: () => Promise<T>, keep: (v: T) => boolean, now: () => number = Date.now): Promise<T> {
  const read = async (): Promise<Stamped<T>> => {
    const hit = await readEdge(key, keep, now);
    if (hit) return hit;
    const at = now(); // 읽기 시작 시각: 그 뒤에 바뀐 값은 담기지 않았을 수 있다
    const fresh = { at, value: await load() };
    if (keep(fresh.value)) await writeEdge(key, fresh);
    return fresh;
  };
  return (await memo(key, memoMs, read, (s) => keep(s.value), now, (s) => s.at + SHARED_TTL_MS)).value;
}
