package kr.gachon.guardrail.mlops;

import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EvidenceDocServiceTest {
    @Test void splitsOnBlankLinesAndJoinsWrappedLines() {
        var text = "뇌졸중이 의심되면 증상이 시작된 시각을\n확인하고 바로 119에 연락한다.\r\n\r\n  \n짧음\n\n"
                + "한쪽 팔다리 힘 빠짐과 말 어눌함은 뇌졸중 의심 증상이다.";
        assertEquals(List.of("뇌졸중이 의심되면 증상이 시작된 시각을 확인하고 바로 119에 연락한다.",
                "한쪽 팔다리 힘 빠짐과 말 어눌함은 뇌졸중 의심 증상이다."), EvidenceDocService.paragraphs(text));
    }

    @Test void capsLongParagraphs() {
        var p = EvidenceDocService.paragraphs("가".repeat(6000));
        assertEquals(1, p.size());
        assertEquals(EvidenceDocService.MAX_PARAGRAPH, p.get(0).length());
    }

    @Test void emptyTextHasNoParagraphs() {
        assertTrue(EvidenceDocService.paragraphs("\n\n  \n").isEmpty());
    }
}
