// In-memory notifications only. Titles come from masked server responses; no data is persisted.
import type { SavedSession } from '../../api/history.ts';

const listeners = new Set<(sessionId: number | null) => void>();
const updates = new Set<(row: SavedSession) => void>();
export function historyDeleted(sessionId: number | null) { listeners.forEach(listener => listener(sessionId)); }
export function onHistoryDeleted(listener: (sessionId: number | null) => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function historyUpdated(row: SavedSession) { updates.forEach(listener => listener(row)); }
export function onHistoryUpdated(listener: (row: SavedSession) => void) {
  updates.add(listener);
  return () => { updates.delete(listener); };
}
