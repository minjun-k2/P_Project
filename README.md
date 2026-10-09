# P_Project

**AI 기반 산업별 IT 직무 역량 분석 및 채용공고 추천 서비스**
가천대학교 컴퓨터공학과 P프로젝트 · AI 트랙

채용공고를 '산업 × 역량' 데이터로 구조화하는 3개의 AI 모델과, 이를 개인별 공고 추천 · 역량 갭 분석 · 산업별 역량 지도로 전달하는 웹 서비스 및 관리자 웹.

## AI 모델

| 모델 | 역할 |
|---|---|
| M1 역량 추출 (NER) | 공고·이력서에서 기술스택·자격증·경력 등 역량 추출 |
| M2 산업 도메인 분류 | 공고 내용 기준으로 산업 분류 |
| M3 적합도 매칭·추천 | 내 역량과 공고 비교 → 적합도(%) · 부족 역량 |

## 폴더 구조

```
frontend/
  web/          사용자 웹 (React)
  admin/        관리자 웹 (React)
backend/        API 서버 (Spring Boot)
ai/
  collector/    채용공고 수집기
  training/     M1·M2·M3 학습·평가
  inference/    AI 추론 서버 (FastAPI)
infra/          AWS 인프라 (Terraform)
docs/           협업 규칙, API 명세, ERD, 회의록
```

## 시작하기

1. 협업 규칙을 먼저 읽어 주세요 → [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)
2. `.env.example`을 복사해 `.env`를 만들고 키를 채웁니다. **`.env`는 절대 커밋하지 않습니다.**

## 팀

| 역할 | 이름 | GitHub |
|---|---|---|
| AI 모델 | | |
| AI 서비스 · MLOps | | |
| 백엔드 · 클라우드 | | |
| 프론트엔드 · UX | | |
