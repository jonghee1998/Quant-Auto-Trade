import 'server-only';
import { shared } from './edgeCache';
import { TRACK_RECORD_SQL, TRACK_VERDICT_SQL, recordExps } from './labRecordView';
import type { TrackExp } from './labTracks';

/** DB 실험 기록과 AI 판정에서 계산한 트랙별 시도(시도·유망·탈락). DB를 못 읽으면 null — 화면은 '실험 기록을 확인하지 못했어요.' */
export function getTrackRecord(): Promise<TrackExp[] | null> {
  return shared('labtrack', 60_000, readTrackRecord, (v) => v !== null);
}

async function readTrackRecord(): Promise<TrackExp[] | null> {
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const sql = neon(url);
    const [rows, verdicts] = await Promise.all([
      sql.query(TRACK_RECORD_SQL),
      // 판정 표가 아직 없을 때(배포가 마이그레이션보다 먼저 된 동안)만 판정 0개로 본다. 다른 실패는 아래에서 전체 null.
      sql.query(TRACK_VERDICT_SQL).catch((e: unknown) => {
        if ((e as { code?: unknown } | null)?.code === '42P01') return [];
        throw e;
      }),
    ]);
    // 판정을 못 읽었는데 떨어진 실험을 유망으로 보이지 않게, 둘 다 목록일 때만 계산한다.
    return Array.isArray(rows) && Array.isArray(verdicts) ? recordExps(rows, verdicts) : null;
  } catch (e) {
    console.error('getTrackRecord: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}
