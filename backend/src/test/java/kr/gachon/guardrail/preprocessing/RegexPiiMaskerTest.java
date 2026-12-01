package kr.gachon.guardrail.preprocessing;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.text.Normalizer;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class RegexPiiMaskerTest {
    private final RegexPiiMasker masker = new RegexPiiMasker(new ObjectMapper());

    @Test
    void masksEachTypeAndMultipleItemsWithoutReturningRawValues() {
        // All values are fictional; do not use patient/user records in tests.
        List<String[]> cases = List.of(
                new String[]{"제 이름은 김가온입니다", "김가온", "NAME", "[이름]"},
                new String[]{"가온님이 질문합니다", "가온", "NAME", "[이름]"},
                new String[]{"김가온님이 질문합니다", "김가온", "NAME", "[이름]"},
                new String[]{"연락처는 010-0000-0000", "010-0000-0000", "PHONE", "[전화]"},
                new String[]{"+82 10 0000 0000", "+82 10 0000 0000", "PHONE", "[전화]"},
                new String[]{"000101-1000000", "000101-1000000", "RRN", "[주민번호]"},
                new String[]{"주민번호: 000101", "000101", "RRN", "[주민번호]"},
                new String[]{"fixture@example.invalid", "fixture@example.invalid", "EMAIL", "[이메일]"},
                new String[]{"주소: 가상시 가상구 가상로 123입니다", "가상시", "ADDRESS", "[주소]"},
                new String[]{"가상로 123 101동 202호", "가상로", "ADDRESS", "[주소]"},
                new String[]{"제   이름은   김가온입니다", "김가온", "NAME", "[이름]"}
        );
        for (int i = 0; i < cases.size(); i++) {
            String[] c = cases.get(i);
            MaskedText result = masker.mask(c[0]);
            assertTrue(!result.text().contains(c[1]) && result.text().contains(c[3])
                    && result.counts().getOrDefault(c[2], 0) > 0, "mask case " + i);
            assertFalse(result.toString().contains(c[1]), "safe diagnostic text " + i);
        }
        MaskedText multiple = masker.mask("제 이름은 김가온입니다. 010-0000-0000, 주민번호 000101-1000000. "
                + "주소: 가상시 가상구 가상로 123입니다. fixture@example.invalid");
        assertTrue(multiple.counts().keySet().containsAll(List.of("NAME", "PHONE", "RRN", "ADDRESS", "EMAIL")));
        assertTrue(List.of("김가온", "010-0000-0000", "000101-1000000", "가상시", "fixture@example.invalid")
                .stream().noneMatch(multiple.text()::contains), "multiple identifiers removed");
    }

    @Test
    void preservesMedicalLanguageAndOrdinaryQuestions() {
        List<String> questions = List.of(
                "기침과 두통이 있어요. 어느 진료과로 가나요?", "당뇨병과 고혈압이 있어요",
                "약 이름은 타이레놀입니다", "병 이름은 당뇨병입니다", "의사 선생님 질문이 있어요",
                "수시로 100번 기침하고 운동 30분 하면 다리가 아파요", "119 안내가 필요할까요?"
        );
        for (int i = 0; i < questions.size(); i++) {
            String text = questions.get(i);
            MaskedText result = masker.mask(text);
            assertTrue(result.text().equals(text) && result.counts().isEmpty(), "medical preservation " + i);
        }
    }

    @Test
    void handlesNormalizationOverlapAndRepeatedMasking() {
        String input = Normalizer.normalize("제 이름은 김가온입니다. 김가온님 010-0000-0000", Normalizer.Form.NFD);
        MaskedText masked = masker.mask(input);
        assertTrue(!masked.text().contains("김가온") && masked.counts().get("NAME") == 2);
        assertTrue(masker.mask(masked.text()).text().equals(masked.text()), "idempotent tokens");
        assertThrows(UnsupportedOperationException.class, () -> masked.counts().put("NAME", 20));
        MaskedText overlap = masker.mask("주소: 가상시 가상구 가상로 123, fixture@example.invalid입니다");
        assertTrue(!overlap.text().contains("가상시") && !overlap.text().contains("fixture@example.invalid")
                && overlap.counts().containsKey("ADDRESS") && overlap.counts().containsKey("EMAIL"),
                "overlap must not expose the remaining address");
    }

    @Test
    void failsClosedOnInvalidInputAndInvalidRuleResource() {
        assertThrows(MaskingException.class, () -> masker.mask(null));
        assertThrows(MaskingException.class, () -> masker.mask("x".repeat(20_001)));
        ObjectMapper brokenMapper = new ObjectMapper() {
            @Override
            public com.fasterxml.jackson.databind.JsonNode readTree(java.io.InputStream stream) {
                throw new IllegalArgumentException("SYNTHETIC_PRIVATE_EXCEPTION");
            }
        };
        IllegalStateException error = assertThrows(IllegalStateException.class, () -> new RegexPiiMasker(brokenMapper));
        assertTrue(error.getCause() == null && !error.getMessage().contains("SYNTHETIC_PRIVATE_EXCEPTION"));
    }
}
