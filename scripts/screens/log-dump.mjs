#!/usr/bin/env node
// 퀀트 사본(엔진 2.141.0 scripts/orch/screens-log.mjs와 같음): 엔진 2.141이 engine-stable에 오르기 전에도 사파리 사진을 로그로 꺼내려고 둔다.
// (엔진 2.141.0: 허브 scripts/screens/log-dump.mjs를 모든 프로젝트가 쓰게 엔진으로 — 사파리 사진 먼저 고름)
// 화면 사진을 CI 실행 기록(로그)에 글자로 찍고, 그 기록에서 다시 사진으로 되돌린다.
// 왜: PM 작업 환경은 GitHub artifact(zip) 내려받기가 막혀 있어서, 화면 변경 사진을 보려면
// 따로 8~10분짜리 임시 실행을 돌려야 했다(12-18 주간 잠금 선택 칸: 요청 → 첫 사진 22분).
// 이제 PR의 screens 잡이 사진을 로그에 찍고, PM은 잡 로그(gh api .../actions/jobs/{id}/logs)만 받아
// `node scripts/screens/log-dump.mjs in <로그> <폴더>`로 되돌린다. 푸시 뒤 약 2분이면 사진을 본다.
//
// 쓰는 법:
//   node scripts/screens/log-dump.mjs out [폴더=.screens]   → 고른 사진을 표준 출력에 찍음
//   node scripts/screens/log-dump.mjs in <로그 파일> <폴더>  → 로그 속 사진을 폴더에 PNG로 저장
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const BEGIN = "=====SHOT-BEGIN ";
export const END = "=====SHOT-END ";
export const LINE = 8000;
// 로그가 너무 커지지 않게: 사진 한 장 약 160~190KB → 글자로 약 250KB. 12장이면 약 3MB.
export const MAX_FILES = 12;
export const MAX_BYTES = 4 * 1024 * 1024;

// 고르는 순서(엔진 2.141.0): 1) 사파리(WebKit) 390 2) 사파리 360 3) 크롬 390(펼침·접힘 같은 추가 사진 뺀 것) 4) 추가 390 사진.
// 360·430 크롬 사진은 artifact에만. 사용자 확인용이라 사파리 사진이 크기 한도에 밀려 빠지면 안 된다.
const EXTRA = /-(expanded|collapsed|read|phases)-\d+\.png$/;
export function pickShots(names) {
  const png = names.filter((n) => /^[\w.-]+\.png$/.test(n)).sort();
  const wk = (w) => png.filter((n) => /webkit/i.test(n) && new RegExp(`-${w}\\.png$`).test(n));
  const chrome = png.filter((n) => !/webkit/i.test(n) && /-390\.png$/.test(n) && !EXTRA.test(n));
  const extra = png.filter((n) => !/webkit/i.test(n) && /-390\.png$/.test(n) && EXTRA.test(n));
  return [...new Set([...wk(390), ...wk(360), ...chrome, ...extra])].slice(0, MAX_FILES);
}

export function encode(entries) {
  // entries: [{ name, data: Buffer }]
  const out = [];
  let total = 0;
  for (const { name, data } of entries) {
    if (!/^[\w.-]+\.png$/.test(name)) continue;
    if (total + data.length > MAX_BYTES) { out.push(`(사진 크기 한도 ${MAX_BYTES}바이트를 넘어 ${name}은 뺌 — artifact에는 있음)`); continue; }
    total += data.length;
    const b64 = data.toString("base64");
    out.push(BEGIN + name);
    for (let i = 0; i < b64.length; i += LINE) out.push(b64.slice(i, i + LINE));
    out.push(END + name);
  }
  return out.join("\n") + "\n";
}

// GitHub 잡 로그는 줄마다 앞에 시각("2026-12-18T14:03:11.1234567Z ")이 붙는다. 그걸 떼고 읽는다.
const STAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?/;

export function decode(text) {
  const shots = new Map();
  let cur = null;
  let buf = [];
  for (const raw of String(text).split(/\r?\n/)) {
    // 로그 조각 경계마다 줄 앞에 BOM(U+FEFF)이 끼는 일이 있다(12-18 #693 실제 로그: 큰 사진 1장이 그래서 안 풀림).
    const line = raw.replace(/^\uFEFF/, "").replace(STAMP, "");
    if (line.startsWith(BEGIN)) { cur = line.slice(BEGIN.length).trim(); buf = []; continue; }
    if (cur && line.startsWith(END)) {
      const name = line.slice(END.length).trim();
      if (name === cur && /^[\w.-]+\.png$/.test(name)) {
        const data = Buffer.from(buf.join(""), "base64");
        // 잘린 사진(로그 잘림)은 PNG 머리글로 걸러서 '있다'고 보지 않는다.
        if (data.length > 8 && data.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))) shots.set(name, data);
      }
      cur = null; buf = [];
      continue;
    }
    if (cur) {
      if (/^[A-Za-z0-9+/=]*$/.test(line)) buf.push(line);
      else { cur = null; buf = []; } // 중간에 다른 글이 끼면 그 사진은 버린다
    }
  }
  return shots;
}

function main(argv) {
  const [mode, a, b] = argv;
  if (mode === "out") {
    const dir = a || ".screens";
    if (!fs.existsSync(dir)) { console.log(`(사진 폴더 ${dir} 없음)`); return 0; }
    const names = pickShots(fs.readdirSync(dir));
    process.stdout.write(encode(names.map((name) => ({ name, data: fs.readFileSync(path.join(dir, name)) }))));
    console.log(`사진 ${names.length}장을 로그에 찍음. 되돌리기: node <엔진>/screens-log.mjs in <잡 로그> <폴더>`);
    return 0;
  }
  if (mode === "in" && a && b) {
    const shots = decode(fs.readFileSync(a, "utf8"));
    fs.mkdirSync(b, { recursive: true });
    for (const [name, data] of shots) fs.writeFileSync(path.join(b, name), data);
    console.log(`사진 ${shots.size}장 저장: ${[...shots.keys()].join(", ") || "(없음)"}`);
    return shots.size ? 0 : 1;
  }
  console.error("쓰는 법: log-dump.mjs out [폴더] | log-dump.mjs in <로그> <폴더>");
  return 2;
}

// process.exit()를 쓰면 파이프로 나가는 큰 출력이 다 나가기 전에 끝나서 사진이 잘린다(시험에서 확인) → exitCode만 둔다.
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
