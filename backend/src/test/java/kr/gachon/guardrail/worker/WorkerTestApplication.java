package kr.gachon.guardrail.worker;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.UUID;
import kr.gachon.guardrail.GuardrailApplication;
import kr.gachon.guardrail.llm.OpenAiClient;
import kr.gachon.guardrail.llm.OpenAiSettings;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.core.env.Environment;

/** Test-classpath-only HTTP application. No additional endpoints, no external LLM requests. */
public class WorkerTestApplication {
    public static void main(String[] args) {
        // Explicit isolated DB name prevents accidental execution against the development DB.
        String url=System.getenv("DB_URL");
        if(url==null || !url.matches("jdbc:mariadb://[^/]+/guardrail_worker_it_[a-z0-9]+"))
            throw new IllegalStateException("An isolated worker test database is required");
        new SpringApplicationBuilder(GuardrailApplication.class,FixtureBeans.class).run(args);
    }
    public static class FixtureBeans {
        @Bean @Primary
        OpenAiClient fixtureClient(ObjectMapper json,Environment environment) {
            boolean enabled=Boolean.parseBoolean(System.getenv("WORKER_TEST_LLM"));
            var settings=new OpenAiSettings(enabled?UUID.randomUUID().toString():"",enabled?"fixture-model":"",
                    8192,1024,1,3,false,environment);
            return new OpenAiClient(settings,json) {
                @Override public Reply generate(List<Message> conversation) {
                    if(Boolean.parseBoolean(System.getenv("PASTE_TEST_FORBID_LLM"))) {
                        try { java.nio.file.Files.writeString(java.nio.file.Path.of("/tmp/guardrail-llm-called"),"called"); }
                        catch(java.io.IOException ignored) { throw new AssertionError("LLM sentinel failed"); }
                        throw new AssertionError("Paste checks must never call an LLM");
                    }
                    try { Thread.sleep(250); }
                    catch(InterruptedException interrupted) { Thread.currentThread().interrupt(); throw new Failure("LLM_INTERRUPTED"); }
                    // Synthetic non-medical text, intentionally includes a supplementary Unicode character.
                    return new Reply("검증용 문장입니다. 😀 두 번째 검증 문장입니다.",3,5);
                }
            };
        }
    }
}
