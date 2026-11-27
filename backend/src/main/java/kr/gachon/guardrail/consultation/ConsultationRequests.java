package kr.gachon.guardrail.consultation;

public final class ConsultationRequests {
    private ConsultationRequests() {}

    public record Question(String question) {
        @Override public String toString() { return "Question[redacted]"; }
    }

    public record Update(String title, Boolean pinned) {
        @Override public String toString() { return "Update[redacted]"; }
    }
}
