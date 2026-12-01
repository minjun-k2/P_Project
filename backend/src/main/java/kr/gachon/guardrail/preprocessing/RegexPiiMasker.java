package kr.gachon.guardrail.preprocessing;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.InputStream;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
public class RegexPiiMasker implements TextMasker {
    public static final int MAX_TEXT_LENGTH = 20_000;
    private static final Pattern WORD = Pattern.compile("[가-힣]+");
    private final Map<String, String> tokens;
    private final Map<String, Set<String>> wordLists;
    private final List<Rule> rules;

    public RegexPiiMasker(ObjectMapper mapper) {
        try (InputStream stream = new ClassPathResource("preprocessing/pii-rules-prototype.json").getInputStream()) {
            JsonNode data = mapper.readTree(stream);
            Map<String, String> loadedTokens = new HashMap<>();
            data.required("tokens").fields().forEachRemaining(e -> loadedTokens.put(e.getKey(), e.getValue().asText()));
            tokens = Map.copyOf(loadedTokens);
            Map<String, Set<String>> lists = new HashMap<>();
            data.required("word_lists").fields().forEachRemaining(e ->
                    lists.put(e.getKey(), Set.copyOf(Arrays.asList(e.getValue().asText().split("\\s+")))));
            wordLists = Map.copyOf(lists);
            List<Rule> compiled = new ArrayList<>();
            for (JsonNode rule : data.required("rules")) {
                String regex = rule.required("pattern").asText();
                Iterator<Map.Entry<String, JsonNode>> variables = data.required("vars").fields();
                while (variables.hasNext()) {
                    var entry = variables.next();
                    regex = regex.replace("{" + entry.getKey() + "}", entry.getValue().asText());
                }
                // Accept repeated/Unicode whitespace without changing match offsets.
                regex = regex.replace("\\s?", "\\s*");
                Pattern pattern = Pattern.compile(regex, Pattern.UNICODE_CHARACTER_CLASS);
                int group = rule.required("group").asInt();
                String type = rule.required("type").asText();
                if (group < 0 || group > pattern.matcher("").groupCount() || !tokens.containsKey(type)) {
                    throw new IllegalArgumentException();
                }
                compiled.add(new Rule(compiled.size(), type, group, pattern, rule));
            }
            if (compiled.isEmpty() || !tokens.keySet().equals(Set.of("NAME", "PHONE", "RRN", "ADDRESS", "EMAIL"))) {
                throw new IllegalArgumentException();
            }
            rules = List.copyOf(compiled);
        } catch (Exception exception) {
            // Invalid/missing rules stop startup; never fall back to a pass-through masker.
            throw new IllegalStateException("개인정보 가림 규칙을 불러올 수 없습니다");
        }
    }

    @Override
    public MaskedText mask(String input) {
        try {
            if (input == null || input.codePointCount(0, input.length()) > MAX_TEXT_LENGTH) throw new MaskingException();
            String text = Normalizer.normalize(input, Normalizer.Form.NFC);
            List<Span> candidates = new ArrayList<>();
            for (Rule rule : rules) {
                Matcher matcher = rule.pattern.matcher(text);
                while (matcher.find()) {
                    int start = matcher.start(rule.group);
                    int end = matcher.end(rule.group);
                    while (start >= 0 && start < end && isSpace(text.charAt(start))) start++;
                    while (end > start && isSpace(text.charAt(end - 1))) end--;
                    if (start >= 0 && end > start && !skip(rule, text, text.substring(start, end), matcher.start())) {
                        candidates.add(new Span(start, end, rule.type, rule.priority));
                    }
                }
            }
            candidates.sort(Comparator.comparing(Span::type).thenComparingInt(Span::start));
            List<Span> merged = new ArrayList<>();
            for (Span span : candidates) {
                if (!merged.isEmpty()) {
                    Span last = merged.get(merged.size() - 1);
                    if (last.type.equals(span.type) && span.start <= last.end) {
                        merged.set(merged.size() - 1, new Span(last.start, Math.max(last.end, span.end),
                                last.type, Math.min(last.priority, span.priority)));
                        continue;
                    }
                }
                merged.add(span);
            }
            // Resolve overlaps per segment: never discard an entire address because an email/phone
            // inside it has higher priority, which could expose the rest of the matched address.
            TreeSet<Integer> boundaries = new TreeSet<>();
            for (Span span : merged) {
                boundaries.add(span.start);
                boundaries.add(span.end);
            }
            List<Integer> positions = new ArrayList<>(boundaries);
            List<Span> accepted = new ArrayList<>();
            for (int i = 0; i + 1 < positions.size(); i++) {
                int start = positions.get(i);
                int end = positions.get(i + 1);
                Span selected = merged.stream().filter(s -> s.start <= start && s.end >= end)
                        .min(Comparator.comparingInt(Span::priority)).orElse(null);
                if (selected == null) continue;
                if (!accepted.isEmpty()) {
                    Span previous = accepted.get(accepted.size() - 1);
                    if (previous.end == start && previous.type.equals(selected.type)) {
                        accepted.set(accepted.size() - 1, new Span(previous.start, end, selected.type, selected.priority));
                        continue;
                    }
                }
                accepted.add(new Span(start, end, selected.type, selected.priority));
            }
            StringBuilder output = new StringBuilder();
            Map<String, Integer> counts = new HashMap<>();
            int last = 0;
            for (Span span : accepted) {
                output.append(text, last, span.start).append(tokens.get(span.type));
                counts.merge(span.type, 1, Integer::sum);
                last = span.end;
            }
            output.append(text, last, text.length());
            return new MaskedText(output.toString(), counts);
        } catch (RuntimeException exception) {
            throw new MaskingException();
        }
    }

    private boolean skip(Rule rule, String text, String capture, int start) {
        JsonNode config = rule.config;
        Set<String> excluded = words(config, "exclude_words_from");
        Set<String> suffixes = new HashSet<>(strings(config, "exclude_suffixes"));
        suffixes.addAll(words(config, "exclude_suffixes_from"));
        if (excluded.contains(capture) || suffixes.stream().anyMatch(capture::endsWith)) return true;
        if (config.path("strip_trailing_i").asBoolean() && capture.endsWith("이")) {
            String stem = capture.substring(0, capture.length() - 1);
            if (wordLists.getOrDefault("NAME_NOT", Set.of()).contains(stem) || excluded.contains(stem)) return true;
        }
        String first = capture.split("[\\s0-9]", 2)[0];
        String[] parts = capture.split("\\s+");
        if (words(config, "exclude_first_token_from").contains(first)
                || strings(config, "exclude_first_token_suffixes").stream().anyMatch(first::endsWith)
                || words(config, "exclude_last_token_from").contains(parts[parts.length - 1])
                || strings(config, "exclude_prefixes").stream().anyMatch(capture::startsWith)
                || words(config, "exclude_contains_from").stream().anyMatch(capture::contains)) return true;
        Set<String> notAfter = strings(config, "not_after_words");
        if (!notAfter.isEmpty()) {
            List<String> before = new ArrayList<>();
            Matcher matcher = WORD.matcher(text.substring(Math.max(0, start - 20), start));
            while (matcher.find()) before.add(matcher.group());
            for (String word : before.subList(Math.max(0, before.size() - 3), before.size())) {
                if (notAfter.stream().anyMatch(word::endsWith)) return true;
            }
        }
        return false;
    }

    private Set<String> words(JsonNode node, String field) {
        return wordLists.getOrDefault(node.path(field).asText(), Set.of());
    }

    private static Set<String> strings(JsonNode node, String field) {
        Set<String> values = new HashSet<>();
        node.path(field).forEach(value -> values.add(value.asText()));
        return values;
    }

    private static boolean isSpace(char ch) {
        return Character.isWhitespace(ch) || Character.isSpaceChar(ch);
    }

    private record Rule(int priority, String type, int group, Pattern pattern, JsonNode config) {}
    private record Span(int start, int end, String type, int priority) {}
}
