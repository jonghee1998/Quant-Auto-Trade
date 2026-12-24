import 'server-only';
import { shared } from './edgeCache';
import { TRACK_RECORD_SQL, recordExps } from './labRecordView';
import type { TrackExp } from './labTracks';

/** DB 실험 기록에서 계산한 트랙별 시도(시도·유망·탈락). DB를 못 읽으면 null — 화면은 '실험 기록을 확인하지 못했어요.' */
export function getTrackRecord(): Promise<TrackExp[] | null> {
  return shared('labtrack', 60_000, readTrackRecord, (v) => v !== null);
}

async function readTrackRecord(): Promise<TrackExp[] | null> {
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  try {
    const { neon } = await import('@neondatabase/serverless');
    const rows = await neon(url).query(TRACK_RECORD_SQL);
    return Array.isArray(rows) ? recordExps(rows) : null;
  } catch (e) {
    console.error('getTrackRecord: DB 읽기 실패', e instanceof Error ? e.name : 'unknown');
    return null;
  }
}
