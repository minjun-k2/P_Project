# DB 덤프

| 파일 | 내용 |
|---|---|
| `guardrail_db_20261215_공개용.sql` | 2026-12-15 운영 서버(Azure, MariaDB 10.11) `guardrail` DB. 표 24개 구조 전체 + 데이터 |

- **빠진 데이터 2가지** (표 구조는 있음)
  - `EVIDENCE_DOC` 근거 문단 128,548건: AI Hub 데이터 원문이라 재배포 금지 → GitHub에 올리지 않음
  - `USERS` 관리자 계정: 비밀번호 해시라 뺌
- 들어 있는 데이터: AI 버전(`MODEL_VERSION` M1 · M2 · IDX 모두 ACTIVE), 승격 지표(`VERSION_METRIC`), 운영 배포 기록(`DEPLOYMENT`), 근거 문서 묶음 3개(`EVIDENCE_DOCUMENT`: 법정응급증상 4 · 의학지식 29,425 · 의료진답변 99,119), 워커 상태
- 전체 덤프(원문 포함)는 저장소 밖에 두고 학과에 따로 제출한다
- 복원: 빈 MariaDB에서 `mariadb -u root -p < guardrail_db_20261215_공개용.sql` (DB `guardrail`을 만든다). `USERS`가 비어 있으니 관리자는 `backend/scripts/create-admin.py`로 다시 만든다(첫 계정 id = 1)
- 2026-12-15 임시 DB에 복원해 표 24개 · 버전 3개 ACTIVE를 확인했다
