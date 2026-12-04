import { ApiError, errorMessage } from '../../api/client.ts';
import type { ConsultationApi } from '../../api/consultations.ts';
import { retainEmergency } from '../../api/emergency.ts';
import type { EmergencyInfo } from '../../api/emergency.ts';
import { isProcessing, toCheckView } from './result.ts';
import type { CheckView } from './result.ts';
import type { HistoryApi } from '../../api/history.ts';

export interface ChatTurn {
  id: number;
  question: string;
  phase: 'sending' | 'checking' | 'settled' | 'paused' | 'request-error' | 'poll-error';
  checkId: string | null;
  result: CheckView | null;
  error: string | null;
  storedAnswer?: string;
  systemMessages?: string[];
  storedSessionId?: number;
}

export interface ConversationSnapshot {
  turns: ChatTurn[];
  sessionId: number | null;
  emergency: EmergencyInfo | null;
  busy: boolean;
  error: string | null;
  blockedUntil: number;
  title: string | null;
  loadingHistory: boolean;
}

export function questionError(question: string): string | null {
  if (!question.trim()) return '건강 질문을 입력해 주세요.';
  if (Array.from(question).length > 1000) return '질문은 1,000자 이내로 입력해 주세요.';
  return null;
}

const uncertain = '전송 결과를 확인하지 못했습니다. 서버가 접수했을 수 있어 자동으로 다시 보내지 않습니다.';

/** In-memory chat only. No raw question, answer, check result or session ID is persisted. */
export class Conversation {
  private snapshot: ConversationSnapshot = {
    turns: [], sessionId: null, emergency: null, busy: false, error: null, blockedUntil: 0, title: null, loadingHistory: false,
  };
  private listeners = new Set<() => void>();
  private active = false;
  private version = 0;
  private nextId = 0;
  private operation: { turnId: number; method: 'POST' | 'GET'; abort: AbortController } | null = null;
  private openingSessionId: number | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private polls = 0;
  private readonly intervalMs: number;
  private readonly maxPolls: number;
  private readonly validateQuestion: (question: string) => string | null;

  constructor(private readonly api: Pick<ConsultationApi, 'send' | 'check'>,
    policy: { intervalMs?: number; maxPolls?: number; validateQuestion?: (question: string) => string | null } = {}, private readonly history?: Pick<HistoryApi, 'detail'>) {
    this.intervalMs = policy.intervalMs ?? 1500;
    this.maxPolls = policy.maxPolls ?? 40;
    this.validateQuestion = policy.validateQuestion ?? questionError;
  }

  getSnapshot = () => this.snapshot;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  private publish(patch: Partial<ConversationSnapshot>) {
    this.snapshot = { ...this.snapshot, ...patch };
    this.listeners.forEach(listener => listener());
  }

  private updateTurn(id: number, patch: Partial<ChatTurn>, extra: Partial<ConversationSnapshot> = {}) {
    const turns = this.snapshot.turns.map(turn => turn.id === id ? { ...turn, ...patch } : turn);
    this.publish({ turns, busy: turns.some(turn => ['sending', 'checking'].includes(turn.phase)), ...extra });
  }

  private stopOperation() {
    ++this.version;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.operation?.abort.abort();
    this.operation = null;
    this.openingSessionId = null;
  }

  pause() {
    this.active = false;
    this.stopOperation();
    const turns = this.snapshot.turns.map(turn => {
      if (turn.phase === 'sending') return { ...turn, phase: 'request-error' as const, error: uncertain };
      if (turn.phase === 'checking') return { ...turn, phase: 'paused' as const };
      return turn;
    });
    this.publish({ turns, busy: false, loadingHistory: false,
      ...(this.snapshot.loadingHistory ? { error: '기록 불러오기를 중단했습니다. 기록 목록에서 다시 선택해 주세요.' } : {}) });
  }

  resume() {
    if (this.active) return;
    this.active = true;
    const paused = this.snapshot.turns.find(turn => turn.phase === 'paused' && turn.checkId);
    if (paused) {
      this.updateTurn(paused.id, { phase: 'checking' });
      void this.fetchResult(paused.id, this.version);
    }
  }

  newConversation(retainGuidance = false) {
    this.stopOperation();
    this.polls = 0;
    this.publish({ turns: [], sessionId: null, emergency: retainGuidance ? this.snapshot.emergency : null, busy: false, error: null, title: null, loadingHistory: false });
    // A known Retry-After remains effective across a new chat for the same account.
  }

  dispose() {
    this.active = false;
    this.stopOperation();
    this.snapshot = { turns: [], sessionId: null, emergency: null, busy: false, error: null, blockedUntil: 0, title: null, loadingHistory: false };
    this.listeners.clear();
  }

  forgetHistory(deletedId: number | null) {
    const includesSaved = this.snapshot.turns.some(turn => turn.storedSessionId !== undefined
      && (deletedId === null || turn.storedSessionId === deletedId));
    if (!includesSaved && (deletedId === null ? this.snapshot.sessionId === null && this.openingSessionId === null
      : deletedId !== this.snapshot.sessionId && deletedId !== this.openingSessionId)) return;
    this.stopOperation();
    // Erase deleted content and IDs immediately; an emergency instruction remains valid.
    this.publish({ turns: [], sessionId: null, title: null, loadingHistory: false, busy: false, error: null });
  }

  updateHistoryTitle(sessionId: number, title: string) {
    if (this.snapshot.sessionId === sessionId) this.publish({ title });
  }

  async openHistory(sessionId: number): Promise<boolean> {
    if (!this.active || !this.history) return false;
    this.stopOperation();
    const version = this.version;
    const abort = new AbortController();
    this.operation = { turnId: 0, method: 'GET', abort };
    this.openingSessionId = sessionId;
    this.publish({ busy: true, loadingHistory: true, error: null, turns: this.snapshot.turns.map(turn =>
      turn.phase === 'sending' ? { ...turn, phase: 'request-error', error: uncertain }
        : turn.phase === 'checking' ? { ...turn, phase: 'paused' } : turn) });
    try {
      const detail = await this.history.detail(sessionId, abort.signal);
      if (!this.active || version !== this.version) return false;
      const turns: ChatTurn[] = [];
      for (const message of detail.messages) {
        if (message.sender === 'USER') {
          turns.push({ id: ++this.nextId, question: message.content, checkId: message.check_id, phase: 'settled', result: null, error: null, storedSessionId: sessionId });
        } else {
          let turn = turns.at(-1);
          if (!turn) { turn = { id: ++this.nextId, question: '', checkId: message.check_id, phase: 'settled', result: null, error: null, storedSessionId: sessionId }; turns.push(turn); }
          if (!turn.checkId) turn.checkId = message.check_id;
          if (message.sender === 'AI') turn.storedAnswer = [turn.storedAnswer, message.content].filter(Boolean).join('\n');
          else turn.systemMessages = [...(turn.systemMessages ?? []), message.content];
        }
      }
      this.publish({ sessionId, title: detail.title, turns });
      // One sequential GET per saved check. Old summary grades never establish inspection completion.
      for (const turn of turns) {
        if (!turn.checkId) continue;
        try {
          const response = await this.api.check(turn.checkId, abort.signal);
          if (!this.active || version !== this.version) return false;
          const view = toCheckView(response);
          this.updateTurn(turn.id, { result: view }, { busy: true, emergency: retainEmergency(this.snapshot.emergency, view.emergency) });
        } catch (error) {
          if (!this.active || version !== this.version) return false;
          this.updateTurn(turn.id, { phase: 'poll-error', error: errorMessage(error) }, { busy: true,
            emergency: retainEmergency(this.snapshot.emergency, error instanceof ApiError ? error.emergency ?? null : null) });
          break;
        }
      }
      if (!this.active || version !== this.version) return false;
      this.operation = null;
      this.openingSessionId = null;
      this.publish({ loadingHistory: false, busy: false });
      const latest = this.snapshot.turns.at(-1);
      if (latest?.result && isProcessing(latest.result) && latest.phase !== 'poll-error') {
        this.polls = 0;
        this.updateTurn(latest.id, { phase: 'checking' });
        this.timer = setTimeout(() => { this.timer = null; void this.fetchResult(latest.id, version); }, this.intervalMs);
      }
      return true;
    } catch (error) {
      if (!this.active || version !== this.version) return false;
      this.operation = null;
      this.openingSessionId = null;
      this.publish({ busy: false, loadingHistory: false, error: errorMessage(error) });
      return false;
    }
  }

  async send(question: string): Promise<boolean> {
    if (!this.active || this.snapshot.busy) return false;
    const invalid = this.validateQuestion(question);
    if (invalid) { this.publish({ error: invalid }); return false; }
    if (this.snapshot.blockedUntil > Date.now()) {
      this.publish({ error: '요청이 많습니다. 안내된 대기 시간이 지난 뒤 다시 보내 주세요.' });
      return false;
    }
    const id = ++this.nextId;
    const version = this.version;
    const abort = new AbortController();
    this.operation = { turnId: id, method: 'POST', abort };
    this.publish({ busy: true, error: null, turns: [...this.snapshot.turns, {
      id, question, phase: 'sending', checkId: null, result: null, error: null,
    }] });
    try {
      const response = await this.api.send(question, this.snapshot.sessionId, abort.signal);
      if (!this.active || version !== this.version) return true;
      this.operation = null;
      const view = toCheckView(response);
      this.polls = 0;
      this.updateTurn(id, { phase: 'checking', checkId: response.check_id, result: view, storedSessionId: response.session_id ?? undefined }, {
        sessionId: response.session_id, emergency: retainEmergency(this.snapshot.emergency, view.emergency),
      });
      // Exactly one GET also confirms terminal FAILED responses; never poll these indefinitely.
      await this.fetchResult(id, version);
    } catch (error) {
      if (!this.active || version !== this.version) return true;
      this.operation = null;
      const ambiguous = error instanceof ApiError && ['network', 'timeout', 'protocol'].includes(error.kind);
      this.updateTurn(id, { phase: 'request-error', error: ambiguous ? `${errorMessage(error)} ${uncertain}` : errorMessage(error) }, {
        emergency: retainEmergency(this.snapshot.emergency, error instanceof ApiError ? error.emergency ?? null : null),
        blockedUntil: error instanceof ApiError && error.retryAfter
          ? Date.now() + error.retryAfter * 1000 : this.snapshot.blockedUntil,
      });
    }
    return true;
  }

  async refresh(turnId: number) {
    if (!this.active || this.snapshot.busy) return;
    const turn = this.snapshot.turns.find(item => item.id === turnId);
    if (!turn?.checkId) return;
    this.polls = 0;
    this.updateTurn(turnId, { phase: 'checking', error: null });
    await this.fetchResult(turnId, this.version);
  }

  /** Resume a standalone check using the same bounded polling/cancellation, without a POST. */
  async openCheck(checkId: string) {
    if (!this.active || this.snapshot.busy || !/^[A-Za-z0-9_-]{1,20}$/.test(checkId)) return;
    this.stopOperation(); this.polls = 0;
    const id = ++this.nextId;
    this.publish({ turns: [{ id, question: '', checkId, result: null, phase: 'checking', error: null }], sessionId: null, title: null, busy: true, error: null });
    await this.fetchResult(id, this.version);
  }

  private async fetchResult(id: number, version: number) {
    const turn = this.snapshot.turns.find(item => item.id === id);
    if (!this.active || version !== this.version || !turn?.checkId) return;
    const abort = new AbortController();
    this.operation = { turnId: id, method: 'GET', abort };
    ++this.polls;
    try {
      const response = await this.api.check(turn.checkId, abort.signal);
      if (!this.active || version !== this.version) return;
      this.operation = null;
      const view = toCheckView(response);
      // Preserve per-turn guidance as well as the conversation's pinned emergency banner.
      view.emergency = retainEmergency(turn.result?.emergency ?? null, view.emergency);
      const pending = isProcessing(view);
      this.updateTurn(id, { result: view, phase: pending ? 'checking' : 'settled', error: null }, {
        emergency: retainEmergency(this.snapshot.emergency, view.emergency),
      });
      if (!pending) return;
      if (this.polls >= this.maxPolls) {
        this.updateTurn(id, { phase: 'poll-error', error: '검사 결과 조회가 지연되어 자동 조회를 멈췄습니다. 검사 상태를 다시 확인할 수 있습니다.' });
        return;
      }
      this.timer = setTimeout(() => { this.timer = null; void this.fetchResult(id, version); }, this.intervalMs);
    } catch (error) {
      if (!this.active || version !== this.version) return;
      this.operation = null;
      this.updateTurn(id, { phase: 'poll-error', error: errorMessage(error) }, {
        emergency: retainEmergency(this.snapshot.emergency, error instanceof ApiError ? error.emergency ?? null : null),
      });
    }
  }
}
