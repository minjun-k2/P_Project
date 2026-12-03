package kr.gachon.guardrail.mlops;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * 학습 쪽(버전 등록·재학습 작업 보고) 내부 키. 워커 키(WORKER_TOKEN)와 따로 둔다:
 * 워커 VM에 학습 키가 없으므로 워커가 털려도 버전을 등록할 수는 없다.
 * MLOPS_TRAINING_TOKEN이 비어 있으면 학습 쪽 내부 API는 모두 401이다.
 */
@Component
public class MlopsSettings {
    private final byte[] trainingToken;

    public MlopsSettings(@Value("${MLOPS_TRAINING_TOKEN:}") String trainingToken) {
        this.trainingToken = trainingToken.isBlank() || trainingToken.length() > 1024
                ? new byte[0] : trainingToken.getBytes(StandardCharsets.UTF_8);
    }

    public boolean acceptsTraining(String supplied) {
        return trainingToken.length > 0 && supplied != null && supplied.length() <= 1024
                && MessageDigest.isEqual(trainingToken, supplied.getBytes(StandardCharsets.UTF_8));
    }

    @Override public String toString() { return "MlopsSettings[redacted]"; }
}
