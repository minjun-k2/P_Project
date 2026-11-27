package kr.gachon.guardrail.preprocessing;

public class MaskingException extends RuntimeException {
    public MaskingException() {
        // Do not attach the original exception: its message may contain private input.
        super("개인정보 가림 실패: 외부 전달 및 저장이 차단되었습니다");
    }
}
