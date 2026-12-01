import { errorMessage } from '../../api/client.ts';
import type { HistoryApi, SavedSession } from '../../api/history.ts';
import { historyDeleted, historyUpdated } from './events.ts';

export function sortedSessions(rows: SavedSession[]): SavedSession[] {
  return [...new Map(rows.map(row => [row.session_id, row])).values()].sort((a, b) => Number(b.pinned) - Number(a.pinned)
    || Date.parse(b.updated_at) - Date.parse(a.updated_at) || b.session_id - a.session_id);
}
export function searchLoaded(rows: SavedSession[], query: string) {
  const text = query.trim().normalize('NFKC').toLocaleLowerCase('ko-KR');
  return rows.filter(row => row.title.normalize('NFKC').toLocaleLowerCase('ko-KR').includes(text));
}
export function historySection(row: SavedSession, now = Date.now()) {
  if (row.pinned) return '고정';
  const day = (value: number) => Math.floor((value + 9 * 3600_000) / 86400_000);
  const delta = day(now) - day(Date.parse(row.updated_at));
  return delta === 0 ? '오늘' : delta === 1 ? '어제' : delta >= 2 && delta <= 7 ? '지난 7일' : '이전';
}

interface HistorySnapshot { rows: SavedSession[]; page: number; hasMore: boolean; loading: boolean; mutating: boolean; error: string | null }

export class HistoryStore {
  private snapshot: HistorySnapshot = { rows: [], page: -1, hasMore: false, loading: false, mutating: false, error: null };
  private listeners = new Set<() => void>();
  private abort: AbortController | null = null;
  private version = 0;
  private active = false;
  private size = 20;
  constructor(private readonly api: Pick<HistoryApi, 'list' | 'update' | 'remove' | 'removeAll'>) {}
  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private publish(patch: Partial<HistorySnapshot>) { this.snapshot = { ...this.snapshot, ...patch }; this.listeners.forEach(listener => listener()); }

  open() { this.active = true; void this.refresh(); }
  close() {
    this.active = false; ++this.version; this.abort?.abort(); this.abort = null;
    this.publish({ rows: [], page: -1, hasMore: false, loading: false, error: null });
  }
  refresh() { return this.read(0); }
  loadMore() {
    if (this.snapshot.loading || this.snapshot.mutating || !this.snapshot.hasMore) return Promise.resolve(false);
    return this.read(this.snapshot.page + 1);
  }
  private async read(page: number) {
    if (!this.active) return false;
    this.abort?.abort();
    const version = ++this.version;
    const abort = new AbortController(); this.abort = abort;
    this.publish({ loading: true, error: null });
    try {
      const data = await this.api.list(page, this.size, abort.signal);
      if (!this.active || version !== this.version) return false;
      this.publish({ rows: sortedSessions(page === 0 ? data.sessions : [...this.snapshot.rows, ...data.sessions]), page,
        hasMore: data.sessions.length === this.size, loading: false });
      return true;
    } catch (error) {
      if (this.active && version === this.version) this.publish({ loading: false, error: errorMessage(error) });
      return false;
    }
  }
  private async mutate(operation: () => Promise<unknown>, after?: () => void) {
    if (this.snapshot.mutating) return false;
    this.publish({ mutating: true, error: null });
    try {
      await operation();
      after?.();
      if (this.active) await this.refresh(); // Fetch masked titles; never optimistically retain an unmasked rename.
      return true;
    } catch (error) { this.publish({ error: errorMessage(error) }); return false; }
    finally { this.publish({ mutating: false }); }
  }
  async rename(id: number, title: string) {
    const ok = await this.mutate(() => this.api.update(id, { title }));
    const row = this.snapshot.rows.find(row => row.session_id === id);
    if (ok && row && !this.snapshot.error) historyUpdated(row); // Only the title returned by the server.
    return ok;
  }
  pin(id: number, pinned: boolean) { return this.mutate(() => this.api.update(id, { pinned })); }
  remove(id: number) { return this.mutate(() => this.api.remove(id), () => historyDeleted(id)); }
  removeAll(confirmed: boolean) { return this.mutate(() => this.api.removeAll(confirmed), () => historyDeleted(null)); }
}
