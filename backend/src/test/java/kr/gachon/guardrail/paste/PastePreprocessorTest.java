package kr.gachon.guardrail.paste;

import com.fasterxml.jackson.databind.ObjectMapper;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.preprocessing.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class PastePreprocessorTest {
    private final TextMasker masker=new RegexPiiMasker(new ObjectMapper());
    private PastePreprocessor processor(TextMasker m) {
        var rules=new EmergencyRuleDetector();
        return new PastePreprocessor(new ConsultationPreprocessor(m,rules),m,rules);
    }
    @Test void masksBothInputsAndSourceWithoutLoggingOriginals() {
        var input=processor(masker).process("제 이름은 김가온입니다. 가상 질문", "가상 답변 test@example.invalid 010-0000-0000", "가상 AI");
        assertTrue(input.forward()); assertFalse(input.question().contains("김가온"));
        assertFalse(input.answer().contains("test@example.invalid")); assertFalse(input.answer().contains("010-0000-0000"));
        assertFalse(input.toString().contains("가상"));
    }
    @Test void absentQuestionIsAbsentAndAnswerRulesStillWork() {
        for(String q:new String[]{null,"","  "}) {
            var input=processor(masker).process(q,"숨을 못 쉬어요",null);
            assertNull(input.question()); assertTrue(input.forward()); assertTrue(input.emergency().immediate119());
        }
    }
    @Test void eitherMaskFailureDropsBothInputsAndRetains119() {
        TextMasker failsAnswer=s -> { if(s.contains("답변")) throw new IllegalArgumentException(s); return masker.mask(s); };
        var input=processor(failsAnswer).process("숨을 못 쉬어요","가상 답변",null);
        assertFalse(input.forward()); assertNull(input.question()); assertNull(input.answer()); assertTrue(input.emergency().immediate119());
        TextMasker broken=s -> { throw new IllegalArgumentException(s); };
        input=processor(broken).process(null,"숨을 못 쉬어요",null);
        assertFalse(input.forward()); assertTrue(input.emergency().immediate119());
    }
    @Test void validationCountsCodePointsAndNeverTruncates() {
        var p=processor(masker);
        for(String answer:new String[]{null,""," \n", "가".repeat(5001)})
            assertThrows(ApiException.class,()->p.process(null,answer,null));
        assertThrows(ApiException.class,()->p.process("가".repeat(1001),"답변",null));
        assertThrows(ApiException.class,()->p.process(null,"답변","x".repeat(51)));
        assertEquals(5000,p.process(null,"😀".repeat(5000),null).answer().codePointCount(0,10000));
    }
}
