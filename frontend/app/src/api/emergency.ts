import { emergencyTypes, probability, validDistribution } from './check-result.ts';
import type { EmergencyProbabilities } from './check-result.ts';

export type EmergencyLevel = 'IMMEDIATE_119' | 'URGENT_CARE' | 'GENERAL';

export interface EmergencyInfo {
  level: EmergencyLevel;
  by: string | null;
  guidance: string | null;
  probs?: EmergencyProbabilities;
  alert?: boolean;
  threshold?: number;
  model_level?: EmergencyLevel;
}

/** Public safety/model fields only, also preserving guidance on HTTP errors. */
export function readEmergency(value: unknown): EmergencyInfo | null {
  if (!value || typeof value !== 'object' || !('level' in value) || typeof value.level !== 'string'
    || !['IMMEDIATE_119', 'URGENT_CARE', 'GENERAL'].includes(value.level)) return null;
  const item = value as Record<string, unknown>;
  return {
    // Public level is final guidance; model_level is only the model's argmax.
    // A server alert must still be shown even if the guidance level is inconsistent.
    level: item.alert === true ? 'IMMEDIATE_119' : item.level as EmergencyLevel,
    by: typeof item.by === 'string' && item.by.length <= 30 ? item.by : null,
    guidance: typeof item.guidance === 'string' && item.guidance.length <= 1000 ? item.guidance : null,
    ...(validDistribution(item.probs, emergencyTypes) ? { probs: item.probs } : {}),
    ...(typeof item.alert === 'boolean' ? { alert: item.alert } : {}),
    ...(probability(item.threshold) ? { threshold: item.threshold } : {}),
    ...(typeof item.model_level === 'string' && emergencyTypes.includes(item.model_level as EmergencyLevel)
      ? { model_level: item.model_level as EmergencyLevel } : {}),
  };
}

/** A failed check or a later GENERAL result must never retract an existing instruction. */
export function retainEmergency(previous: EmergencyInfo | null, next: EmergencyInfo | null): EmergencyInfo | null {
  if (!previous) return next;
  if (!next) return previous;
  const order = { GENERAL: 0, URGENT_CARE: 1, IMMEDIATE_119: 2 };
  if (order[next.level] > order[previous.level]) return next;
  // Same level: keep the earlier guidance (often the rule) but take the model probability that arrived later.
  if (order[next.level] === order[previous.level] && !previous.probs && next.probs) {
    return { ...previous, probs: next.probs, ...(previous.threshold === undefined && next.threshold !== undefined ? { threshold: next.threshold } : {}) };
  }
  return previous;
}

/**
 * Banner wording: show the possibility and its source instead of an order.
 * The 119 call button stays visible either way (legal emergency symptom guidance first).
 */
export function emergencyHeadline(emergency: EmergencyInfo): { title: string; detail: string | null } {
  const immediate = emergency.level === 'IMMEDIATE_119';
  const title = immediate ? '즉시 119가 필요할 가능성이 높아요' : '빠른 진료가 필요할 수 있어요';
  const parts: string[] = [];
  const p = emergency.probs?.IMMEDIATE_119;
  if (typeof p === 'number' && Number.isFinite(p)) parts.push(`즉시 119 필요 가능성 ${Math.round(p * 1000) / 10}%`);
  if (emergency.by === 'RULE') parts.push('응급 증상 단어 감지');
  return { title, detail: parts.length ? parts.join(' · ') : null };
}
