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
  return previous;
}
