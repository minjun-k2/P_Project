package kr.gachon.guardrail.common;

public class ApiException extends RuntimeException {
    public final ApiError error;

    public ApiException(ApiError error) {
        super(error.message);
        this.error = error;
    }
}
