package kr.gachon.guardrail.llm;

import java.time.Duration;
import java.util.Arrays;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

/** Never expose this bean through logs, actuator config endpoints or a generated toString. */
@Component
public class OpenAiSettings {
    private final String key;
    public final String model;
    public final int inputBudget;
    public final int outputTokens;
    public final Duration connectTimeout;
    public final Duration responseTimeout;
    public final boolean preview;

    public OpenAiSettings(@Value("${app.llm.api-key:}") String key,
                          @Value("${app.llm.model:}") String model,
                          @Value("${app.llm.max-input-tokens:8192}") int inputBudget,
                          @Value("${app.llm.max-output-tokens:1024}") int outputTokens,
                          @Value("${app.llm.connect-timeout-seconds:3}") int connectSeconds,
                          @Value("${app.llm.response-timeout-seconds:25}") int responseSeconds,
                          @Value("${app.llm.allow-unchecked-preview:false}") boolean preview,
                          Environment environment) {
        if (inputBudget < 4096 || inputBudget > 16384 || outputTokens < 128 || outputTokens > 4096
                || connectSeconds < 1 || connectSeconds > 10 || responseSeconds < 1 || responseSeconds > 30) {
            throw new IllegalArgumentException("Invalid LLM resource limits");
        }
        this.key = key.strip();
        this.model = model.strip();
        this.inputBudget = inputBudget;
        this.outputTokens = outputTokens;
        this.connectTimeout = Duration.ofSeconds(connectSeconds);
        this.responseTimeout = Duration.ofSeconds(responseSeconds);
        var profiles = Arrays.asList(environment.getActiveProfiles());
        this.preview = preview && (profiles.contains("dev") || profiles.contains("local"))
                && !profiles.contains("prod") && !profiles.contains("production");
    }

    String key() { return key; }
    public boolean configured() { return !key.isBlank() && model.matches("[A-Za-z0-9_.:/-]{1,50}"); }
    @Override public String toString() { return "OpenAiSettings[redacted]"; }
}
