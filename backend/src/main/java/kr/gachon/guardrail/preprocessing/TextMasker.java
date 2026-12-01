package kr.gachon.guardrail.preprocessing;

/** Shared by question, pasted-answer and company integrations; never return the original on failure. */
@FunctionalInterface
public interface TextMasker {
    MaskedText mask(String text);
}
