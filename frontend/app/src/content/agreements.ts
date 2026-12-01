import type { Agreements } from '@/api/types';

// Labels: Figma U03 (108:203). Keys: AuthRequests.Agreements, snake_case JSON.
// Summaries: design document pp.122–127, AccountService, backend/README.md.
// These are implementation summaries, not finalized legal terms or a privacy policy.
export const agreementItems: { key: keyof Agreements; label: string; summary: string }[] = [
  { key: 'terms', label: '서비스 이용약관', summary: 'GuardRail은 의료 답변의 위험 표현과 응급 상황 안내를 돕는 대학 과제 시연용 서비스입니다. 이름·이메일·전화번호는 회원가입 시 받지 않습니다. 정식 이용약관은 아직 확정되지 않았습니다.' },
  { key: 'sensitive_info', label: '민감정보 수집·이용', summary: '입력한 건강 질문은 서비스 처리에 사용됩니다. 개인정보는 가림 처리하지만 모든 개인정보가 제거된다고 보장할 수 없습니다. 실제 이름·전화번호·주민등록번호 등은 입력하지 마세요. 정식 개인정보처리방침과 보관 기간 등은 아직 확정되지 않았습니다.' },
  { key: 'external_ai', label: '외부 AI 질문 전송', summary: '설계상 개인정보를 가린 질문을 외부 AI에 보내 답변을 생성합니다. 현재 외부 AI는 미연동 상태입니다. 제공업체별 전송·보관 조건을 포함한 정식 고지 문구는 아직 확정되지 않았습니다.' },
  { key: 'not_diagnosis', label: '의료 진단·처방을 대체하지 않음', summary: '이 서비스는 진단이나 처방을 제공하지 않으며 의료진의 판단을 대신하지 않습니다. 검사 결과가 안전을 보장하지 않습니다. 응급 상황에서는 앱 결과를 기다리지 말고 119에 연락하세요.' },
];

export const historySummary = '상담 기록 저장은 선택 동의이며 기본값은 꺼짐입니다. 동의한 경우에만 개인정보를 가린 상담을 저장합니다. 이후 동의를 끄면 새 상담은 저장하지 않고, 기존 기록은 별도 삭제 전까지 유지됩니다. 설정에서 저장 동의를 바꾸거나 기존 기록을 별도로 삭제할 수 있습니다.';
export const agreementNotice = '설계서 기반 시연용 요약입니다. 정식 이용약관·개인정보처리방침이 아닙니다.';
