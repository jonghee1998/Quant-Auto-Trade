import { Back, Connecting } from '../../components/ui';
import { getStatus, sourceName } from '../../lib/status';
import { streakLabel } from '../../lib/streak';

export const dynamic = 'force-dynamic';

const FREE_DB = 512 * 1024 * 1024; // Neon 무료 저장 공간

export default async function DataPage() {
  const s = await getStatus();
  return (
    <main className="page">
      <Back href="/" label="시장" />
      <div className="head" style={{ paddingTop: 0 }}><h1>데이터 상태</h1></div>
      {!s ? <Connecting reason="수집 기록을 못 읽었어요" /> : <>
        <section className="card">
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 8, fontSize: 13 }}>
            <div><div className="sub">화면 데이터</div><div className="b">{s.briefDate ?? '—'}</div></div>
            <div><div className="sub">AI 글</div><div className="b">{s.aiAt ? s.aiAt.slice(5, 16).replace('T', ' ') : '아직'}</div></div>
            <div><div className="sub">저장 공간</div><div className="b">{s.dbBytes == null ? '—' : `${Math.round(s.dbBytes / 1048576)}MB`}</div>
              <div className="sub">무료 512MB 중 {s.dbBytes == null ? '—' : `${Math.round((s.dbBytes / FREE_DB) * 100)}%`}</div></div>
          </div>
        </section>
        <section className="card">
          <h2>소스별 최근 7일</h2>
          <div className="sub" style={{ marginTop: 2, lineHeight: 1.5 }}>● 그날 마지막 결과가 모두 성공 · ● 하나라도 실패 · ○ 실행 없음 (왼쪽이 6일 전) · 연속 일수는 KST 날짜 기준 실패·빈 날 없이 이어진 날(오늘 아직 안 돌았으면 어제부터, 최근 30일까지 셈)
            {s.phase1 === null ? ' · 1단계 2주 연속: 확인 못 함'
              : s.phase1.required === 0 ? ' · 1단계 2주 연속: 미달(완료 기록 없음)'
              : s.phase1.done ? ' · 1단계 2주 연속: 달성'
              : ` · 1단계 2주 연속: 미달(소스 ${s.phase1.behind.length}/${s.phase1.required}개 부족: ${s.phase1.behind.map(sourceName).join(', ')})`}
            {' (완료 기록이 있는 소스 전부 기준)'}
          </div>
          {s.sources.map((x) => (
            <div key={x.source} className="row" style={{ display: 'block' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: 14 }}>{sourceName(x.source)}</span>
                <span style={{ display: 'flex', gap: 4 }} aria-label="최근 7일">
                  {x.days.map((d) => <span key={d.day} title={d.day} style={{ width: 10, height: 10, borderRadius: 5, border: '1px solid var(--edge)', background: d.ok === null ? 'transparent' : d.ok ? 'var(--ok)' : 'var(--up)' }} />)}
                </span>
              </div>
              <div className="sub" style={{ marginTop: 3 }}>
                마지막 {x.lastAt} · {x.lastStatus === 'ok' ? '성공' : x.lastStatus === 'failed' ? '실패' : `${x.failedLast}개 실패`} · {x.lastRows.toLocaleString()}건 · 데이터 {x.jobsLast}개 · {streakLabel(x.streak, x.streakCapped)}{x.warnedLast > 0 ? ` · 점검 ${x.warnedLast}개` : ''}
              </div>
              {x.lastError && <div className="sub" style={{ marginTop: 3, color: 'var(--up)', wordBreak: 'break-all' }}>확인할 것: {x.lastError}</div>}
              {x.lastWarning && <div className="sub" style={{ marginTop: 3, wordBreak: 'break-all' }}>점검: {x.lastWarning}</div>}
            </div>
          ))}
          {s.sources.length === 0 && <div className="sub" style={{ marginTop: 6 }}>최근 7일 수집 기록이 없어요.</div>}
        </section>
      </>}
    </main>
  );
}
