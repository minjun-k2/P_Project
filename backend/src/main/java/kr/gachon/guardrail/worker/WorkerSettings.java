package kr.gachon.guardrail.worker;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

@Component
public class WorkerSettings {
    public final boolean enabled;
    private final byte[] token;
    public WorkerSettings(@Value("${WORKER_ENABLED:false}") boolean enabled,
                          @Value("${WORKER_TOKEN:}") String token) {
        this.enabled = enabled;
        this.token = token.isBlank() || token.length()>1024 ? new byte[0] : token.getBytes(StandardCharsets.UTF_8);
    }
    public boolean active() { return enabled && token.length > 0; }
    public boolean accepts(String supplied) {
        return active() && supplied != null && supplied.length() <= 1024
                && MessageDigest.isEqual(token, supplied.getBytes(StandardCharsets.UTF_8));
    }
    @Override public String toString() { return "WorkerSettings[redacted]"; }
}
