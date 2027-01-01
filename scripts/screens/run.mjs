// 화면 테스트. 빌드된 앱(next build 이후)을 DB 없이 띄우고 모든 화면(routes.mjs)을 연다.
// 검사: ① 응답 200, 서버 오류 화면 아님, 화면 글자가 있음  ② 서버 로그에 처리 안 된 오류 없음
//       ③ (Playwright 브라우저가 있으면, CI에서는 필수) 390폭에서 페이지 오류·가로 넘침 없음, 스크린샷 <SCREENS_DIR>/<이름>-390.png + 사파리 <이름>-webkit-390·360.png
// DB 연결 정보(DATABASE_URL)는 지우고 띄운다. data 줄은 가짜 자료를 주는 두 번째 서버로 연다. 운영 DB에 닿지 않고, 비밀값이 필요 없다. 하나라도 실패하면 exit 1.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { ROUTES, serverErrorIn, overflowed, retBroken } from './routes.mjs';

const PORT = Number(process.env.PORT || 3100);
const SCREENS_DIR = process.env.SCREENS_DIR || '.screens';
const urlOf = (r) => `http://127.0.0.1:${PORT + (r.data === 'late' ? 2 : r.data ? 1 : 0)}${r.path}`;
const problems = [];

if (!existsSync('.next')) { console.error('빌드 결과(.next)가 없습니다. npm run build 를 먼저 실행하세요'); process.exit(1); }
mkdirSync(SCREENS_DIR, { recursive: true });

const env = { ...process.env };
delete env.DATABASE_URL;
const fake = { ...env, DATABASE_URL: 'postgresql://screens:screens@db.screens.invalid/screens', NODE_OPTIONS: `--import=${new URL('./fake-db.mjs', import.meta.url)}` };
const lateFake = { ...fake, FAKE_SCENE: 'late' }; // 같은 가짜 자료에서 기준일·시세가 12-23인(하루 늦은) 서버
const servers = [env, fake, lateFake].map((e, i) => spawn('npx', ['next', 'start', '-p', String(PORT + i)], { stdio: ['ignore', 'pipe', 'pipe'], detached: true, env: e }));
const logs = [];
for (const s of servers.flatMap((x) => [x.stdout, x.stderr])) createInterface({ input: s, crlfDelay: Infinity }).on('line', (l) => logs.push(l));
const stop = () => { for (const s of servers) try { process.kill(-s.pid, 'SIGKILL'); } catch {} };
process.on('exit', stop);
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { stop(); process.exit(1); });

async function waitReady(data) {
  const end = Date.now() + 60_000;
  while (Date.now() < end) {
    try { if ((await fetch(urlOf({ path: '/terms', data }))).status === 200) return; } catch {}
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error('/terms 가 60초 안에 200 을 주지 않았습니다');
}

await waitReady(false);
await waitReady(true);
await waitReady('late');

// ① 응답·글자
for (const r of ROUTES) {
  let res, html = '';
  try { res = await fetch(urlOf(r)); html = await res.text(); } catch (e) { problems.push(`${r.path}: 열리지 않음 (${e.name})`); continue; }
  if (res.status !== 200) problems.push(`${r.path}: 응답 ${res.status}`);
  else if (serverErrorIn(html)) problems.push(`${r.path}: 서버 오류 화면`);
  else if (!r.click && !html.includes(r.text)) problems.push(`${r.path}: '${r.text}' 글자가 없음`);
  else console.log(`✓ ${r.path} (${html.length}자)`);
}

// ② 서버 로그. 'DB 미설정'은 정상(DB 없이 띄움)이라 오류로 보지 않는다.
const bad = logs.filter((l) => /⨯|Unhandled|TypeError|ReferenceError/.test(l));
if (bad.length) problems.push(`서버 로그 오류 ${bad.length}줄: ${bad.slice(0, 3).join(' | ').slice(0, 300)}`);

// ③ 브라우저
let pw = null;
try { pw = await import('@playwright/test'); } catch {}
const haveBrowser = pw && existsSync(pw.chromium.executablePath());
if (!haveBrowser) {
  if (process.env.CI) problems.push('CI인데 Playwright 브라우저가 없음');
  else console.log('ℹ️ Playwright 브라우저가 없어 화면 열기(③)는 건너뜀 — npx playwright install chromium');
} else {
  // 엔진 2.141.0: 크롬 390에 더해 사파리(WebKit) 390·360도 찍는다(<이름>-webkit-<폭>.png). 아이폰은 사파리 엔진이라 크롬만으론 못 잡는 모양이 있다.
  const runs = [{ type: pw.chromium, tag: '', widths: [390] }];
  if (existsSync(pw.webkit.executablePath())) runs.push({ type: pw.webkit, tag: '-webkit', widths: [390, 360] });
  else if (process.env.CI) problems.push('CI인데 WebKit(사파리 엔진)이 없음 — npx playwright install --with-deps chromium webkit');
  for (const { type, tag, widths } of runs) {
  const browser = await type.launch();
  for (const w of widths) for (const r of ROUTES) {
    const ctx = await browser.newContext({ viewport: { width: w, height: 844 } });
    if (r.watch) await ctx.addInitScript((ids) => localStorage.setItem('quant.watch.v1', JSON.stringify(ids)), r.watch); // 관심 종목: 이 기기 목록에 미리 넣는다
    const page = await ctx.newPage();
    const errs = [];
    page.on('pageerror', (e) => errs.push(e.message));
    page.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
    try {
      await page.goto(urlOf(r), { waitUntil: 'networkidle', timeout: 30_000 });
      for (const name of r.click ?? []) await page.getByRole('button', { name, exact: true }).click();
      await page.getByText(r.text, { exact: false }).first().waitFor({ state: 'visible', timeout: 15_000 });
      const size = await page.evaluate(() => ({ scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth }));
      if (overflowed(size)) problems.push(`${r.path}${tag}: ${w}폭에서 가로 넘침 (${size.scrollWidth}>${size.clientWidth})`);
      if (r.watch) await page.locator('.ret').first().waitFor({ state: 'visible', timeout: 15_000 });
      const rets = await page.evaluate(() => [...document.querySelectorAll('.ret')].map((e) => {
        const rg = document.createRange(); rg.selectNodeContents(e);
        return { text: e.textContent, lines: new Set([...rg.getClientRects()].map((x) => Math.round(x.top))).size, scrollWidth: e.scrollWidth, clientWidth: e.clientWidth };
      }));
      for (const x of rets) if (retBroken(x)) problems.push(`${r.path}${tag}-${w}: 수익률 '${x.text}'이 한 줄이 아님 (${x.lines}줄, ${x.scrollWidth}>${x.clientWidth})`);
      const name = r.path === '/' ? 'home' : r.path.slice(1).replace(/[^\w-]+/g, '-');
      await page.screenshot({ path: `${SCREENS_DIR}/${name}${tag}-${w}.png`, fullPage: true });
    } catch (e) { problems.push(`${r.path}${tag}-${w}: 브라우저에서 확인 실패 (${String(e.message).split('\n')[0].slice(0, 160)})`); }
    if (errs.length) problems.push(`${r.path}${tag}-${w}: 페이지 오류 ${errs.length}개 (${errs[0].slice(0, 160)})`);
    await ctx.close();
  }
  await browser.close();
  }
}

if (problems.length) { console.error(`❌ 화면 테스트 문제 ${problems.length}건\n- ${problems.join('\n- ')}`); process.exit(1); }
console.log(`✅ 화면 ${ROUTES.length}개 모두 열림${haveBrowser ? ' (브라우저 포함)' : ''}`);
process.exit(0);
