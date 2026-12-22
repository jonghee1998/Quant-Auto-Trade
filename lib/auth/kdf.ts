// 브라우저에서 비밀번호를 열쇠로 늘린다(PBKDF2-SHA256, WebCrypto). 비밀번호 원문은 서버로 보내지 않는다.
// 서버(Cloudflare Workers 무료)는 요청마다 CPU 10ms라 느린 해시를 돌릴 수 없어서, 느린 계산을 여기서 한다.
// DB가 새어도 열쇠 해시에서 비밀번호를 맞히려면 추측마다 이 계산(60만 회)을 다시 해야 한다.
// node:crypto를 쓰지 않는다(브라우저 번들). 노드 테스트에서도 globalThis.crypto.subtle로 돈다.

export function b64urlEncode(bytes: Uint8Array): string {
  let s = '';
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function b64urlDecode(s: string): Uint8Array<ArrayBuffer> {
  const pad = s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4);
  const bin = atob(pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** 새 salt(16바이트 무작위, base64url 22자) */
export function newSalt(): string {
  return b64urlEncode(globalThis.crypto.getRandomValues(new Uint8Array(16)));
}

/** 비밀번호 + salt + 횟수 → 열쇠(32바이트 base64url 43자). 비밀번호는 NFC로 맞춘다(기기마다 한글 조합이 달라도 같게). */
export async function deriveKey(password: string, salt: string, iter: number): Promise<string> {
  const subtle = globalThis.crypto.subtle;
  const base = await subtle.importKey('raw', new TextEncoder().encode(password.normalize('NFC')), 'PBKDF2', false, ['deriveBits']);
  const bits = await subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: b64urlDecode(salt) as Uint8Array<ArrayBuffer>, iterations: iter }, base, 256);
  return b64urlEncode(new Uint8Array(bits));
}
