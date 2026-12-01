export type EmergencyLevel = 'IMMEDIATE_119' | 'URGENT_CARE' | 'GENERAL';

export interface EmergencyInfo {
  level: EmergencyLevel;
  by: string | null;
  guidance: string | null;
}

/** Read only the public safety fields, including those on HTTP 429 responses. */
export function readEmergency(value: unknown): EmergencyInfo | null {
  if (!value || typeof value !== 'object' || !('level' in value) || typeof value.level !== 'string'
    || !['IMMEDIATE_119', 'URGENT_CARE', 'GENERAL'].includes(value.level)) return null;
  const item = value as Record<string, unknown>;
  return {
    level: item.level as EmergencyLevel,
    by: typeof item.by === 'string' && item.by.length <= 30 ? item.by : null,
    guidance: typeof item.guidance === 'string' && item.guidance.length <= 1000 ? item.guidance : null,
  };
}

/** A failed check or a later GENERAL result must never retract an existing instruction. */
export function retainEmergency(previous: EmergencyInfo | null, next: EmergencyInfo | null): EmergencyInfo | null {
  if (!previous) return next;
  if (!next) return previous;
  const order = { GENERAL: 0, URGENT_CARE: 1, IMMEDIATE_119: 2 };
  if (order[next.level] > order[previous.level]) return next;
  return previous;
}
