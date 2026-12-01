package kr.gachon.guardrail.llm;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/** Existing collector Chat Completions protocol, with no application retries or body logging. */
@Component
public class OpenAiClient {
    public static final class Failure extends RuntimeException {
        public final String reason;
        public Failure(String reason) { super("External answer generation unavailable"); this.reason = reason; }
    }
    public static final class Message {
        public final String role;
        public final String content;
        public Message(String role, String content) { this.role = role; this.content = content; }
        @Override public String toString() { return "Message[redacted]"; }
    }
    public record Reply(String text, int inputTokens, int outputTokens) {
        @Override public String toString() { return "Reply[redacted]"; }
    }
    private final OpenAiSettings settings;
    private final ObjectMapper json;
    private final HttpClient http;
    private final URI endpoint;
    private final String prompt;

    @Autowired
    public OpenAiClient(OpenAiSettings settings, ObjectMapper json) {
        this(settings, json, URI.create("https://api.openai.com/v1/chat/completions"));
    }

    // Package-private endpoint injection is for local mock HTTP tests; production URL is fixed HTTPS.
    OpenAiClient(OpenAiSettings settings, ObjectMapper json, URI endpoint) {
        this.settings = settings; this.json = json; this.endpoint = endpoint;
        this.http = HttpClient.newBuilder().connectTimeout(settings.connectTimeout)
                .followRedirects(HttpClient.Redirect.NEVER).build();
        try (var resource = getClass().getResourceAsStream("/prompts/health-consultation.txt")) {
            this.prompt = new String(java.util.Objects.requireNonNull(resource).readAllBytes(), StandardCharsets.UTF_8);
        } catch (Exception ignored) { throw new IllegalStateException("Health prompt unavailable"); }
    }

    public OpenAiSettings settings() { return settings; }

    public Reply generate(List<Message> conversation) {
        if (!settings.configured()) throw new Failure("OPENAI_NOT_CONFIGURED");
        if (conversation.isEmpty() || conversation.size() > 5 || !"user".equals(conversation.get(conversation.size() - 1).role)) {
            throw new Failure("LLM_INPUT_LIMIT");
        }
        var messages = new java.util.ArrayList<Map<String, String>>();
        messages.add(Map.of("role", "system", "content", prompt));
        for (var message : conversation) {
            if (!List.of("user", "assistant").contains(message.role) || message.content == null || message.content.isBlank()) throw new Failure("LLM_INPUT_LIMIT");
            messages.add(Map.of("role", message.role, "content", message.content));
        }
        // UTF-8 byte budget is deliberately conservative for BPE text; reserve framing overhead.
        while (bytes(messages) + 512 > settings.inputBudget && messages.size() > 2) messages.remove(1);
        if (bytes(messages) + 512 > settings.inputBudget) throw new Failure("LLM_INPUT_LIMIT");
        CompletableFuture<HttpResponse<byte[]>> pending = null;
        try {
            byte[] body = json.writeValueAsBytes(Map.of("model", settings.model, "messages", messages,
                    "max_completion_tokens", settings.outputTokens, "store", false, "stream", false));
            HttpRequest request = HttpRequest.newBuilder(endpoint).timeout(settings.responseTimeout)
                    .header("Authorization", "Bearer " + settings.key()).header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofByteArray(body)).build();
            pending = http.sendAsync(request, ignored -> new BoundedBody());
            var response = pending.get(settings.responseTimeout.toMillis(), TimeUnit.MILLISECONDS);
            int status = response.statusCode();
            if (status == 401 || status == 403) throw new Failure("LLM_AUTH_FAILED");
            if (status == 429) throw new Failure("LLM_RATE_LIMITED");
            if (status == 404) throw new Failure("LLM_MODEL_UNAVAILABLE");
            if (status < 200 || status >= 300) throw new Failure("LLM_UNAVAILABLE");
            JsonNode data = json.readTree(response.body());
            JsonNode choice = data.path("choices").path(0);
            if (!choice.path("message").path("refusal").isMissingNode() && !choice.path("message").path("refusal").isNull()) throw new Failure("LLM_REFUSED");
            if ("length".equals(choice.path("finish_reason").asText())) throw new Failure("LLM_OUTPUT_LIMIT");
            if (!"stop".equals(choice.path("finish_reason").asText())) throw new Failure("LLM_UNAVAILABLE");
            JsonNode content = choice.path("message").path("content");
            if (!content.isTextual() || content.asText().isBlank()) throw new Failure("LLM_EMPTY_RESPONSE");
            String text = content.asText();
            if (text.codePointCount(0, text.length()) > 10000) throw new Failure("LLM_OUTPUT_LIMIT");
            return new Reply(text, Math.max(0, data.path("usage").path("prompt_tokens").asInt(0)),
                    Math.max(0, data.path("usage").path("completion_tokens").asInt(0)));
        } catch (Failure failure) { throw failure; }
        catch (java.util.concurrent.ExecutionException failure) {
            if (failure.getCause() instanceof java.net.http.HttpTimeoutException) throw new Failure("LLM_TIMEOUT");
            throw new Failure("LLM_UNAVAILABLE");
        }
        catch (TimeoutException ignored) { if (pending != null) pending.cancel(true); throw new Failure("LLM_TIMEOUT"); }
        catch (InterruptedException ignored) { if (pending != null) pending.cancel(true); Thread.currentThread().interrupt(); throw new Failure("LLM_INTERRUPTED"); }
        catch (Exception ignored) { throw new Failure("LLM_UNAVAILABLE"); }
    }

    private static int bytes(List<Map<String, String>> messages) {
        return messages.stream().mapToInt(message -> message.get("content").getBytes(StandardCharsets.UTF_8).length).sum();
    }

    private static final class BoundedBody implements HttpResponse.BodySubscriber<byte[]> {
        private final CompletableFuture<byte[]> body = new CompletableFuture<>();
        private final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        private Flow.Subscription subscription;
        @Override public CompletionStage<byte[]> getBody() { return body; }
        @Override public void onSubscribe(Flow.Subscription subscription) { this.subscription = subscription; subscription.request(Long.MAX_VALUE); }
        @Override public void onNext(List<ByteBuffer> items) {
            for (ByteBuffer item : items) {
                if (bytes.size() + item.remaining() > 65536) { subscription.cancel(); body.completeExceptionally(new Failure("LLM_OUTPUT_LIMIT")); return; }
                byte[] part = new byte[item.remaining()]; item.get(part); bytes.writeBytes(part);
            }
        }
        @Override public void onError(Throwable ignored) { body.completeExceptionally(new Failure("LLM_UNAVAILABLE")); }
        @Override public void onComplete() { body.complete(bytes.toByteArray()); }
    }
}
