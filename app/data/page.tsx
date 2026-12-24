import { Back, Connecting } from '../../components/ui';
import { getStatus, sourceName } from '../../lib/status';
import { streakLabel } from '../../lib/streak';
import { briefState } from '../../lib/briefAge';
import { FREE_DB_BYTES } from '../../lib/storage';

export const dynamic = 'force-dynamic';

const mb = (b: number) => `${(b / 1048576).toFixed(1)}MB`;
const pctOfFree = (b: number) => `${((b / FREE_DB_BYTES) * 100).toFixed(1)}%`;

export default async function DataPage() {
  const s = await getStatus();
  return (
    <main className="page">
      <Back href="/" label="시장" />
      <div className="head" style={{ paddingTop: 0 }}><h1>데이터 상태</h1></div>
      {!s ? <Connecting reason="수집 기록을 못 읽었어요" /> : <>
        <section className="card">
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: 8, fontSize: 13 }}>
            <div><div className="sub">화면 데이터</div><div className="b">{s.briefDate ?? '—'}</div>
              {s.briefDate && briefState(s.briefDate, Date.now()) === 'stale' && <span className="tag warn">새 값 대기</span>}
              {s.briefDate && briefState(s.briefDate, Date.now()) === 'unknown' && <span className="tag warn">날짜 확인 못 함</span>}</div>
            <div><div className="sub">AI 글</div><div className="b">{s.aiAt ? s.aiAt.slice(5, 16).replace('T', ' ') : '아직'}</div></div>
            <div><div className="sub">저장 공간</div><div className="b">{s.dbBytes == null ? '—' : `${Math.round(s.dbBytes / 1048576)}MB`}</div>
              <div className="sub">무료 512MB 중 {s.dbBytes == null ? '—' : `${Math.round((s.dbBytes / FREE_DB_BYTES) * 100)}%`}</div></div>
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
          {s.stopped === null ? <div className="sub" style={{ marginTop: 6 }}>멈춘 소스 확인 못 함</div>
            : s.stopped.map((name) => (
              <div key={name} className="row" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 14 }}>{sourceName(name)}</span>
                <span className="tag warn">최근 7일 실행 없음</span>
              </div>
            ))}
        </section>
        <section className="card">
          <h2>지표 최신 날짜</h2>
          <div className="sub" style={{ marginTop: 2, lineHeight: 1.5 }}>
            {s.macro === null ? '지표 날짜 확인 못 함'
              : s.macro.length === 0 ? '지표 기록이 없어요.'
              : `${s.macro.filter((m) => m.stale).length === 0 ? `지표 ${s.macro.length}개 모두 제때` : `지표 ${s.macro.length}개 중 멈춤 ${s.macro.filter((m) => m.stale).length}개`} · 마지막 기준일이 평소 간격의 3배(최소 14일)보다 오래되면 멈춤`}
          </div>
          {(s.macro ?? []).map((m) => (
            <div key={m.series} className="row" style={{ display: 'block' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
                <span style={{ fontSize: 14, wordBreak: 'break-all' }}>{m.series}</span>
                <span className="sub" style={{ flexShrink: 0 }}>{sourceName(m.source)}</span>
              </div>
              <div className="sub" style={{ marginTop: 3, wordBreak: 'break-all' }}>
                마지막 {m.lastRef} ({m.ageDays}일 전) · {m.cadence}{m.limitDays != null ? ` · 기준 ${m.limitDays}일` : ''}
                {m.stale && <> · <span style={{ color: 'var(--up)' }}>멈춤</span></>}
              </div>
            </div>
          ))}
        </section>
        <section className="card">
          <h2>표별 저장 공간</h2>
          <div className="sub" style={{ marginTop: 2, lineHeight: 1.5 }}>
            {s.tables === null ? '표 크기 확인 못 함'
              : s.tables.top.length === 0 ? '표 기록이 없어요.'
              : <>합계 {mb(s.tables.totalBytes)} · 무료 한도의 {pctOfFree(s.tables.totalBytes)}
                {s.tables.warn && <> · <span style={{ color: 'var(--up)' }}>{s.tables.over ? '무료 한도 넘음' : '무료 한도의 80% 이상'}</span></>}</>}
            {' · 무료 512MB의 80%를 넘으면 경고 · 큰 표 5개(색인 포함)'}
          </div>
          {(s.tables?.top ?? []).map((t) => (
            <div key={t.name} className="row" style={{ display: 'block' }}>
              <div style={{ fontSize: 14, wordBreak: 'break-all' }}>{t.name}</div>
              <div className="sub" style={{ marginTop: 3 }}>
                {mb(t.bytes)} · 무료 한도의 {pctOfFree(t.bytes)} · {t.rows === null ? '행 수 모름' : `행 약 ${t.rows.toLocaleString()}`}
              </div>
            </div>
          ))}
        </section>
      </>}
    </main>
  );
}
