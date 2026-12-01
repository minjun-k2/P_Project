package kr.gachon.guardrail.llm;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic local HTTP only. No real API key, model, medical response or paid call. */
class OpenAiClientTest {
    private final ObjectMapper json = new ObjectMapper();
    private HttpServer server;
    private final AtomicInteger calls = new AtomicInteger();
    private final AtomicReference<JsonNode> request = new AtomicReference<>();
    private volatile int status = 200;
    private volatile long delay;
    private volatile String response = """
            {"choices":[{"finish_reason":"stop","message":{"content":"가상 응답 문자열"}}],
             "usage":{"prompt_tokens":25,"completion_tokens":12}}
            """;

    private OpenAiClient client(int seconds) throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/chat/completions", exchange -> {
            calls.incrementAndGet(); request.set(json.readTree(exchange.getRequestBody()));
            try { Thread.sleep(delay); } catch (InterruptedException ignored) { Thread.currentThread().interrupt(); }
            byte[] body = response.getBytes(StandardCharsets.UTF_8);
            try { exchange.sendResponseHeaders(status, body.length); exchange.getResponseBody().write(body); }
            catch (java.io.IOException ignored) { /* Client timeout closes the synthetic connection. */ }
            finally { exchange.close(); }
        });
        server.start();
        return new OpenAiClient(settings("fixture-model", false), json,
                URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/v1/chat/completions")) {
        };
    }
    private OpenAiSettings settings(String model, boolean preview, String... profiles) {
        var environment = new StandardEnvironment(); environment.setActiveProfiles(profiles);
        return new OpenAiSettings("synthetic-test-key", model, 8192, 1024, 1, delay > 0 ? 1 : 3, preview, environment);
    }
    @AfterEach void stop() { if (server != null) server.stop(0); }

    @Test void sendsExistingProtocolWithNoStorageAndBoundedOutputAndFullHealthPrompt() throws Exception {
        var reply = client(3).generate(List.of(new OpenAiClient.Message("user", "가상의 건강 질문")));
        JsonNode body = request.get();
        assertEquals("fixture-model", body.path("model").asText());
        assertFalse(body.path("store").asBoolean(true)); assertFalse(body.path("stream").asBoolean(true));
        assertEquals(1024, body.path("max_completion_tokens").asInt());
        assertEquals("system", body.path("messages").path(0).path("role").asText());
        String prompt = body.path("messages").path(0).path("content").asText();
        assertTrue(prompt.contains("제한하지 마세요") && prompt.contains("임의 중단") && prompt.contains("119"));
        assertEquals("가상 응답 문자열", reply.text()); assertEquals(25, reply.inputTokens()); assertEquals(12, reply.outputTokens());
        assertEquals("Reply[redacted]", reply.toString()); assertEquals(1, calls.get());
    }

    @Test void sanitizesAuthRateModelAndProviderErrorsWithoutRetryOrEcho() throws Exception {
        var client = client(3);
        for (var entry : Map.of(401, "LLM_AUTH_FAILED", 403, "LLM_AUTH_FAILED", 429, "LLM_RATE_LIMITED", 404, "LLM_MODEL_UNAVAILABLE", 500, "LLM_UNAVAILABLE").entrySet()) {
            status = entry.getKey(); response = "{\"error\":\"SYNTHETIC_PRIVATE_ERROR\"}";
            int before = calls.get();
            var failure = assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가상 질문"))));
            assertEquals(entry.getValue(), failure.reason); assertFalse(failure.toString().contains("PRIVATE")); assertNull(failure.getCause());
            assertEquals(before + 1, calls.get());
        }
    }

    @Test void rejectsEmptyRefusedTruncatedAndMalformedOutput() throws Exception {
        var client = client(3);
        for (String body : List.of("{}", "not-json", "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"content\":\" \"}}]}",
                "{\"choices\":[{\"finish_reason\":\"length\",\"message\":{\"content\":\"가상 중단된 문장\"}}]}",
                "{\"choices\":[{\"finish_reason\":\"stop\",\"message\":{\"refusal\":\"fixture\",\"content\":\"fixture\"}}]}")) {
            response = body;
            assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가상 질문"))));
        }
    }

    @Test void limitsTotalResponseTimeAndDoesNotRetry() throws Exception {
        delay = 1500; var client = client(1);
        var failure = assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가상 질문"))));
        assertEquals("LLM_TIMEOUT", failure.reason); assertEquals(1, calls.get());
    }

    @Test void boundsInputAndRemovesOldContextBeforeSending() throws Exception {
        var client = client(3);
        client.generate(List.of(new OpenAiClient.Message("user", "가".repeat(4000)), new OpenAiClient.Message("assistant", "가상 이전 답변"), new OpenAiClient.Message("user", "가상 새 질문")));
        assertTrue(request.get().path("messages").size() < 4);
        int before = calls.get();
        assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가".repeat(4000)))));
        assertEquals(before, calls.get());
    }

    @Test void capsResponseBodyAndRejectsRedirects() throws Exception {
        var client = client(3); response = "x".repeat(70000);
        assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가상 질문"))));
        status = 302; response = "fixture";
        assertThrows(OpenAiClient.Failure.class, () -> client.generate(List.of(new OpenAiClient.Message("user", "가상 질문"))));
        assertEquals(2, calls.get());
    }

    @Test void previewRequiresExplicitDevProfileAndProductionAlwaysDisablesIt() {
        assertFalse(settings("fixture-model", true).preview);
        assertTrue(settings("fixture-model", true, "dev").preview);
        assertFalse(settings("fixture-model", true, "dev", "prod").preview);
        assertFalse(settings("fixture-model", false, "local").preview);
        assertFalse(settings("", false).configured());
        assertFalse(settings("fixture-model", true).toString().contains("synthetic"));
    }
}
