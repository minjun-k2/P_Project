package kr.gachon.guardrail.preprocessing;

import java.util.Optional;

/** No raw input is retained. A failed result contains emergency guidance but no outbound text. */
public final class PreprocessingResult {
    private final MaskedText masked;
    private final EmergencyAssessment emergency;

    PreprocessingResult(MaskedText masked, EmergencyAssessment emergency) {
        this.masked = masked;
        this.emergency = emergency;
    }

    public boolean canForward() { return masked != null; }
    public Optional<MaskedText> maskedText() { return Optional.ofNullable(masked); }
    public EmergencyAssessment emergency() { return emergency; }

    public String requireMaskedText() {
        if (masked == null) throw new MaskingException();
        return masked.text();
    }

    @Override
    public String toString() {
        return "PreprocessingResult[canForward=" + canForward() + ", emergency=" + emergency + "]";
    }
}
