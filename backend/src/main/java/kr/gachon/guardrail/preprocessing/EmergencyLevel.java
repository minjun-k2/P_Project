package kr.gachon.guardrail.preprocessing;

/** Schema-compatible labels. GENERAL means no rule hit, never medical clearance. */
public enum EmergencyLevel {
    GENERAL, URGENT_CARE, IMMEDIATE_119;

    public EmergencyLevel atLeast(EmergencyLevel other) {
        return other != null && other.ordinal() > ordinal() ? other : this;
    }
}
