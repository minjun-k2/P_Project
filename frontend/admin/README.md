# frontend/admin

관리자 웹 (React · TypeScript · Vite). 담당 남현욱(D)

화면은 Figma '의료 답변 가드레일' 파일의 **'관리자 웹 와이어프레임 (11/27 멘토링 반영)'** 페이지를 따른다(화면 이름 뒤 `필수`·`남으면`·`확장` 표시).
12/4 개발 완료까지는 MLOps 필수 화면만 만든다.

| Figma | 화면 | 경로 | 상태 |
|---|---|---|---|
| A01 | 관리자 로그인 (ADMIN만) | `/login` | 됨 |
| A03 | AI 버전 목록 (M1 · M2 · IDX 탭, 승격 검증셋 지표, 대기·운영·탈락·보관) | `/versions` | 됨 |
| A04·A05 | 버전 상세 · 운영 버전과 지표 비교 · 시험 통과 규칙 · 운영 교체 · 직전 버전으로 되돌리기 | `/versions/:id` | 됨 |
| A06·A07 | 재학습 작업 목록 · 등록 팝업 | `/jobs` | 됨 |
| A08 | 재학습 작업 상세 (단계 · 작업 정보 · 실행 기록) | `/jobs/:id` | 됨 |
| A02·A09·A10·A14·A15 | 운영 현황 · 신고 검수 · 워커 상태 · 근거 문서 | - | 남으면 |

## 실행

```bash
cd frontend/admin
npm install
npm run dev:mock    # 백엔드 없이 가짜 데이터로 (아무 아이디 · 4자 이상 비밀번호) → http://localhost:5173
npm run dev         # 진짜 API: /api 요청을 http://localhost:8080 (Spring Boot)으로 넘김
npm run build       # 타입 검사 + dist/ (Nginx가 제공)
```

## 구조

| 파일 | 하는 일 |
|---|---|
| `src/api/types.ts` | API 응답 모양 (`관리자API_초안.md`) |
| `src/api/client.ts` | 토큰 붙여 부르기, 401이면 refresh로 한 번 다시, 세션은 sessionStorage(탭 닫으면 지워짐) |
| `src/api/admin.ts` | 화면이 부르는 함수. `VITE_USE_MOCK=1`이면 `mock.ts`로 |
| `src/api/mock.ts` | 가짜 데이터(숫자는 지어낸 것). 교체·되돌리기·등록까지 실제처럼 바뀜 |
| `src/api/metrics.ts` | 모델별 지표 이름·표시 방법, 시험 통과 규칙(화면 설명용. 판정은 서버가 저장한 값) |
| `src/pages/*` | 화면 |

- API 약속: [관리자API_초안.md](관리자API_초안.md) (이형진 확인 필요)
- 색은 Figma와 같은 연보라. 좁은 화면에서는 사이드바를 숨긴다
