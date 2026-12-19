import type { NextConfig } from 'next';
// 보안 헤더(허브 상황판 2.41.0과 같은 네 가지): 남의 사이트 틀(iframe) 막기·파일 형식 속이기 막기·주소 흘림 줄이기·카메라 등 끔.
// 허브 매일 점검 S3가 이 네 이름을 확인한다. 화면을 깨뜨릴 수 있는 CSP는 사람이 정한 뒤 넣는다.
const securityHeaders = [
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'X-Frame-Options', value: 'SAMEORIGIN' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
];
const nextConfig: NextConfig = {
  async headers() {
    return [{ source: '/:path*', headers: securityHeaders }];
  },
};
export default nextConfig;
