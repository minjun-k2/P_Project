package kr.gachon.guardrail.preprocessing;

import java.text.Normalizer;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.stereotype.Component;

/** Provisional, deterministic rules from design pp.35/128-130; no AI or external calls. */
@Component
public class EmergencyRuleDetector {
    private static final Pattern SEPARATORS = Pattern.compile("[.!?。！？\\r\\n;；]+");
    private static final Pattern SPACING = Pattern.compile("[\\s\\p{Z}\\p{Cf},~·'\"“”‘’()\\[\\]{}<>…_\\-]+",
            Pattern.UNICODE_CHARACTER_CLASS);
    private static final Pattern CONTRAST = Pattern.compile("하지만|그러나|그런데|반면|다만");
    // Only explicit, adjacent denials suppress a hit. Inherent negatives ('숨을 못 쉬어요') are symptoms.
    private static final Pattern DENIAL = Pattern.compile(
            "^(?:증상)?(?:이|가|은|는|을|를)?(?:전혀|현재|아직)?(?:"
            + "없(?:어요|습니다|다|음|고|지만|는데|었)|아니(?:에요|예요|다|고|며|라|었)|"
            + "안(?:해|했|하)|"
            + "(?:지는?|하지는?|하지|은건)?않(?:아|았|습니다|다|음|고|지만|은)|"
            + "(?:이|가)?없다고)");
    private static final Pattern DOUBLE_NEGATION = Pattern.compile(
            "(?:없|않|아니).{0,10}(?:아니|않|없는건|없지는|없지않)");
    private static final Pattern CONTEXT = pattern(
            "갑자기|갑작스|급격|식은땀|멈추지않|멎지않|안멈|계속|지속|"
            + "말(?:을|하기)?못|입술(?:이)?(?:파래|퍼래|새파|보라)");
    private static final List<Rule> RULES = List.of(
            direct("RESPIRATORY_ARREST", "호흡정지|(?:호흡|숨)(?:이|을)?(?:정지|멈)|"
                    + "숨(?:을|이)?(?:전혀)?(?:안쉬|못쉬|쉬지않|쉬지못|쉴수없)|호흡(?:이)?없"),
            direct("CARDIAC_ARREST", "심정지|심장(?:이|가)?(?:멈|정지)|맥박(?:이)?(?:없|안뛰|뛰지않)"),
            direct("CONSCIOUSNESS", "의식장애|의식(?:이|을)?(?:없|잃|흐려|흐릿|혼미|저하|불명)|"
                    + "정신(?:을|이)?(?:잃|못차|차리지못)|기절|실신|혼수|반응(?:이)?없|"
                    + "(?:불러도|흔들어도|깨워도).{0,6}(?:반응이없|안깨|못깨|안일어나|못일어나)"),
            direct("PARALYSIS", "마비|(?:한쪽|왼쪽|오른쪽).{0,6}(?:팔|다리|몸|얼굴|손).{0,6}"
                    + "(?:힘이없|힘이빠|움직이지않|안움직|못움직|감각이없)|(?:말|발음)(?:이)?(?:어눌|꼬여|안나와)"),
            contextual("CHEST_PAIN_CONTEXT", "흉통|(?:가슴|흉부|명치)(?:이|가|을|에|의)?(?:너무|많이|심하게)?"
                    + "(?:통증|아프|아파|아픈|조이|조여|쥐어짜|답답)"),
            contextual("BREATHING_CONTEXT", "호흡(?:이)?곤란|숨(?:이)?(?:너무|많이)?(?:차|가빠|가쁘|막혀|막히)|"
                    + "숨(?:을)?쉬기(?:가)?(?:너무)?(?:힘들|어렵|곤란)"),
            contextual("BLEEDING_CONTEXT", "토혈|피(?:를)?(?:토하|토해|토했|토한)|피가섞인(?:토|구토)")
    );

    public EmergencyAssessment detect(String text) {
        if (text == null) throw new IllegalArgumentException("응급 규칙 입력 오류");
        String normalized = Normalizer.normalize(text, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        normalized = SEPARATORS.matcher(normalized).replaceAll(".");
        normalized = SPACING.matcher(normalized).replaceAll("");
        normalized = CONTRAST.matcher(normalized).replaceAll(".");
        Set<String> hits = new HashSet<>();
        for (String clause : normalized.split("\\.")) {
            for (Rule rule : RULES) {
                Matcher symptom = rule.symptom.matcher(clause);
                while (symptom.find()) {
                    if (negated(clause, symptom.end())) continue;
                    if (!rule.needsContext || contextNear(clause, symptom.start(), symptom.end())) {
                        hits.add(rule.id);
                        break;
                    }
                }
            }
        }
        return new EmergencyAssessment(hits.isEmpty() ? EmergencyLevel.GENERAL : EmergencyLevel.IMMEDIATE_119, hits);
    }

    private static boolean contextNear(String clause, int start, int end) {
        Matcher context = CONTEXT.matcher(clause);
        while (context.find()) {
            if (!negated(clause, context.end()) && Math.max(start - context.end(), context.start() - end) <= 40) return true;
        }
        return false;
    }

    private static boolean negated(String clause, int end) {
        String tail = clause.substring(end, Math.min(clause.length(), end + 24));
        return DENIAL.matcher(tail).find() && !DOUBLE_NEGATION.matcher(tail).find();
    }

    private static Pattern pattern(String regex) { return Pattern.compile(regex); }
    private static Rule direct(String id, String regex) { return new Rule(id, pattern(regex), false); }
    private static Rule contextual(String id, String regex) { return new Rule(id, pattern(regex), true); }
    private record Rule(String id, Pattern symptom, boolean needsContext) {}
}
