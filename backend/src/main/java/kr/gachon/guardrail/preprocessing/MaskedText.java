package kr.gachon.guardrail.preprocessing;

import java.util.Map;

/** A successful regex pass, not a guarantee that all personal information was found. */
public final class MaskedText {
    private final String text;
    private final Map<String, Integer> counts;

    MaskedText(String text, Map<String, Integer> counts) {
        if (text == null || text.isBlank()) throw new MaskingException();
        this.text = text;
        this.counts = Map.copyOf(counts);
    }

    public String text() { return text; }
    public Map<String, Integer> counts() { return counts; }

    @Override
    public String toString() {
        return "MaskedText[counts=" + counts + "]";
    }
}
