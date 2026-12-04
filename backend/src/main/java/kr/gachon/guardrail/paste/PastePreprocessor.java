package kr.gachon.guardrail.paste;

import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.preprocessing.*;
import org.springframework.stereotype.Component;

/** Validates optional question / required external answer without constructing a substitute question. */
@Component
public class PastePreprocessor {
    private final ConsultationPreprocessor questions;
    private final TextMasker masker;
    private final EmergencyRuleDetector rules;
    public PastePreprocessor(ConsultationPreprocessor questions, TextMasker masker, EmergencyRuleDetector rules) {
        this.questions=questions; this.masker=masker; this.rules=rules;
    }
    public record Input(String question,String answer,String sourceAi,boolean forward,EmergencyAssessment emergency) {
        @Override public String toString() { return "PasteInput[redacted]"; }
    }
    public Input process(String question,String answer,String sourceAi) {
        validate(answer,5000,true); validate(question,1000,false); validate(sourceAi,50,false);
        boolean hasQuestion=question!=null && !blank(question);
        PreprocessingResult q=hasQuestion?questions.preprocess(question):null;
        EmergencyAssessment emergency=q==null?new EmergencyAssessment(EmergencyLevel.GENERAL,java.util.Set.of()):q.emergency();
        String maskedAnswer=null,maskedSource=null;
        try { emergency=emergency.merge(rules.detect(answer)); }
        catch(RuntimeException ignored) { emergency=emergency.merge(EmergencyAssessment.unavailable()); }
        boolean forward=q==null || q.canForward();
        try {
            maskedAnswer=masker.mask(answer).text();
            emergency=emergency.merge(rules.detect(maskedAnswer));
            if(sourceAi!=null && !blank(sourceAi)) {
                maskedSource=masker.mask(sourceAi).text(); validate(maskedSource,50,false);
            }
        } catch(RuntimeException ignored) { forward=false; }
        // A failure in either input drops BOTH texts. Raw input is never returned or logged.
        return new Input(forward && q!=null?q.requireMaskedText():null,forward?maskedAnswer:null,
                forward?maskedSource:null,forward,emergency);
    }
    private static boolean blank(String s) { return s.codePoints().allMatch(c -> Character.isWhitespace(c)||Character.isSpaceChar(c)||Character.getType(c)==Character.FORMAT); }
    private static void validate(String s,int limit,boolean required) {
        if((required && (s==null || blank(s))) || (s!=null && s.codePointCount(0,s.length())>limit)) throw new ApiException(ApiError.INPUT);
    }
}
