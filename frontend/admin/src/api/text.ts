/** 백엔드 EvidenceDocService.paragraphs와 같은 규칙: 빈 줄로 나누고, 줄바꿈은 공백, 10자 미만은 뺌 */
export function splitParagraphs(text: string): string[] {
  return text.replace(/\r\n/g, "\n").split(/\n\s*\n/).map(b => b.replace(/\s+/g, " ").trim()).filter(p => p.length >= 10);
}
