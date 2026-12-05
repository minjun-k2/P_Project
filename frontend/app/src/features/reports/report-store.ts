import { ApiError, errorMessage } from '../../api/client.ts';
import { reportInputError } from '../../api/reports.ts';
import type { ReportsApi, ReportRecord, ReportTargets, ReportType } from '../../api/reports.ts';

export interface ComposerState {
  options: ReportTargets | null; index: number | null; type: ReportType | null; content: string;
  loading: boolean; submitting: boolean; reportId: string | null; uncertain: boolean; duplicate: boolean; error: string | null;
}
const initial = (): ComposerState => ({ options: null, index: null, type: null, content: '', loading: false,
  submitting: false, reportId: null, uncertain: false, duplicate: false, error: null });

export class ReportComposer {
  private state = initial();
  private listeners = new Set<() => void>();
  private read: AbortController | null = null;
  private version = 0;
  constructor(private readonly api: ReportsApi) {}
  getSnapshot = () => this.state;
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  private patch(value: Partial<ComposerState>) { this.state = { ...this.state, ...value }; this.listeners.forEach(fn => fn()); }
  async open(checkId: string) {
    this.close(); const version = this.version;
    const read = new AbortController(); this.read = read; this.patch({ loading: true });
    try {
      const options = await this.api.targets(checkId, read.signal);
      if (version === this.version) this.patch({ options, index: options.targets[0].sentence_index, type: options.targets[0].types[0] });
    } catch (e) { if (version === this.version) this.patch({ error: errorMessage(e) }); }
    finally { if (version === this.version) { this.read = null; this.patch({ loading: false }); } }
  }
  select(index: number | null) {
    if (this.locked()) return;
    const target = this.state.options?.targets.find(t => t.sentence_index === index);
    if (target) this.patch({ index, type: target.types[0], error: null });
  }
  choose(type: ReportType) {
    if (!this.locked() && this.state.options?.targets.find(t => t.sentence_index === this.state.index)?.types.includes(type))
      this.patch({ type, error: null });
  }
  edit(content: string) { if (!this.locked() && this.state.options?.content_allowed) this.patch({ content, error: null }); }
  private locked() { return this.state.loading || this.state.submitting || !!this.state.reportId || this.state.uncertain || this.state.duplicate; }
  async submit(): Promise<boolean> {
    if (this.locked()) return false;
    const options = this.state.options;
    const input = { check_id: options?.check_id ?? '', type: this.state.type!,
      ...(this.state.index !== null ? { sentence_index: this.state.index } : {}), ...(this.state.content.trim() ? { content: this.state.content } : {}) };
    const error = reportInputError(input, options);
    if (error || !options) { this.patch({ error }); return false; }
    const version = this.version; this.patch({ submitting: true, error: null });
    try {
      const reportId = await this.api.create(input, options);
      if (version === this.version) this.patch({ reportId, content: '' });
      return true;
    } catch (e) {
      if (version === this.version) {
        const uncertain = e instanceof ApiError && ['network', 'timeout', 'protocol', 'cancelled'].includes(e.kind);
        const duplicate = e instanceof ApiError && e.code === 618;
        this.patch({ uncertain, duplicate, error: uncertain
          ? '접수 완료 여부를 확인하지 못했습니다. 자동 재전송하지 않습니다. 내 신고 내역에서 먼저 확인해 주세요.'
          : duplicate ? '같은 대상·유형의 신고가 이미 접수되어 있습니다. 내 신고 내역을 확인해 주세요.' : errorMessage(e) });
      }
      return false;
    } finally { if (version === this.version) this.patch({ submitting: false }); }
  }
  close() { ++this.version; this.read?.abort(); this.read = null; this.state = initial(); this.listeners.forEach(fn => fn()); }
}

export class ReportsStore {
  private state = { rows: [] as ReportRecord[], selected: null as ReportRecord | null,
    loading: false, total: 0, page: -1, error: null as string | null };
  private listeners = new Set<() => void>();
  private read: AbortController | null = null;
  private version = 0;
  constructor(private readonly api: ReportsApi) {}
  getSnapshot = () => this.state;
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  private patch(value: Partial<typeof this.state>) { this.state = { ...this.state, ...value }; this.listeners.forEach(fn => fn()); }
  async load(page = 0) {
    this.read?.abort(); const version = ++this.version; const read = new AbortController(); this.read = read;
    this.patch({ loading: true, selected: null, error: null });
    try {
      const data = await this.api.list(page, 20, read.signal);
      if (version !== this.version) return;
      const rows = page === 0 ? data.reports : [...this.state.rows, ...data.reports];
      this.patch({ rows: rows.filter((r, i) => rows.findIndex(x => x.report_id === r.report_id) === i), total: data.total, page });
    } catch (e) { if (version === this.version) this.patch({ error: errorMessage(e) }); }
    finally { if (version === this.version) this.patch({ loading: false }); }
  }
  async detail(id: string) {
    this.read?.abort(); const version = ++this.version; const read = new AbortController(); this.read = read;
    this.patch({ loading: true, error: null });
    try { const selected = await this.api.detail(id, read.signal); if (version === this.version) this.patch({ selected }); }
    catch (e) { if (version === this.version) this.patch({ error: errorMessage(e) }); }
    finally { if (version === this.version) this.patch({ loading: false }); }
  }
  back() { this.read?.abort(); ++this.version; this.patch({ selected: null, loading: false, error: null }); }
  close() { this.back(); this.patch({ rows: [], total: 0, page: -1 }); }
}
