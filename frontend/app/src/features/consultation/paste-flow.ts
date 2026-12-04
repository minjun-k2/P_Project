import type { PasteApi, PasteInput } from '../../api/paste.ts';
import { pasteInputError } from '../../api/paste.ts';
import { Conversation } from './conversation.ts';

/** Reuses chat's GET polling and cancellation. Input exists only during the explicit submission. */
export class PasteFlow {
  readonly conversation: Conversation;
  private input: PasteInput | null = null;
  constructor(api: Pick<PasteApi, 'create' | 'check'>, policy: { intervalMs?: number; maxPolls?: number } = {}) {
    this.conversation = new Conversation({
      send: (_question, _sessionId, signal) => {
        if (!this.input) throw new Error('검사 입력이 없습니다.');
        return api.create(this.input, signal);
      }, check: api.check.bind(api),
    }, { ...policy, validateQuestion: () => null });
  }
  async submit(input: PasteInput): Promise<boolean> {
    if (pasteInputError(input) || this.input || this.conversation.getSnapshot().busy) return false;
    this.input = input;
    try {
      this.conversation.newConversation(true);
      // An absent question remains absent; no answer-as-question or invented context.
      return await this.conversation.send(input.question ?? '');
    } finally { this.input = null; }
  }
}
