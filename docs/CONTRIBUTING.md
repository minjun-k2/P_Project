# 협업 규칙

## 1. 브랜치 구조

```
main          발표·제출용. 마일스톤(주차 말)에만 development에서 합칩니다.
development   모두의 작업이 모이는 곳. 항상 실행되는 상태를 유지합니다.
이름          각자 작업 브랜치 (영어, 예: minjun). 여기서만 작업합니다.
```

- `main`, `development`에는 **직접 push하지 않습니다.** 반드시 PR로만 합칩니다.
- 브랜치 이름은 **영어**로 만듭니다. 한글 이름은 터미널·CI에서 깨질 수 있습니다.

## 2. 머지 규칙

PR은 **올린 사람이 직접 머지**합니다. 팀장 승인을 기다리지 않습니다.
PR 없이 `development`에 바로 push하지는 않습니다. PR 기록이 남아야 진도 점검 때 "누가 무엇을 언제 했는지" 보여줄 수 있고, 동시에 올리다가 남의 작업을 덮어쓰는 실수도 막을 수 있습니다.

| PR 종류 | 머지 방법 |
|---|---|
| **내 폴더만 바꾼 PR** (예: `ai/collector/`만 수정) | 리뷰 없이 본인이 바로 머지 |
| **여럿이 같이 쓰는 파일을 바꾼 PR** | 팀원 1명이 확인한 뒤 본인이 머지 |
| **`development` → `main`** (통합 버전) | 팀장만 머지 |

여럿이 같이 쓰는 파일:
- `.env.example`, `.gitignore`, `README.md`
- `docs/` 안의 API 명세, ERD, 이 문서
- `.github/` 설정 (PR 템플릿, CODEOWNERS, CI)

**머지 전에 최신 `development` 받기**: PR 화면에 충돌(conflict) 표시가 뜨면, **PR을 올린 사람이** 내 브랜치에서 `git pull origin development`로 충돌을 해결하고 다시 push한 뒤 머지합니다.

## 3. 처음 한 번만

```bash
cd ~/development
git clone https://github.com/minjun-k2/P_Project.git
cd P_Project

# GitHub 계정 이메일과 같은지 확인 (다르면 기여 기록이 내 프로필에 안 잡힙니다)
git config --global user.email

# 내 브랜치 만들기
git switch development
git switch -c 내이름
git push -u origin 내이름

# 환경 변수 파일 만들기 (키 값은 팀 내부에서 따로 전달)
cp .env.example .env
```

## 4. 매일 작업 흐름

**시작할 때**
1. VS Code 왼쪽 아래 브랜치 이름이 **내 이름인지** 확인합니다.
2. 다른 사람 작업을 받아옵니다.
   ```bash
   git pull origin development
   ```
   그냥 `git pull`은 내 브랜치만 받아옵니다. 꼭 `origin development`를 붙이세요.

**작업하면서**
- 자주 커밋하고 push합니다.

**기능 하나가 끝나면** (최소 1~2일에 한 번)
1. 실행해서 에러가 없는지 확인합니다.
2. `git pull origin development`로 최신 내용을 한 번 더 받아옵니다.
3. GitHub에서 **내 브랜치 → `development`**로 Pull Request를 만듭니다.
4. **2. 머지 규칙**에 따라 머지합니다 (Create a merge commit). 내 폴더만 바꿨으면 바로, 같이 쓰는 파일을 바꿨으면 팀원 1명 확인 후.
5. 같은 내 브랜치에서 계속 작업합니다. 다음 작업을 시작할 때 다시 `git pull origin development`부터 합니다.

> "다 만들고 한 번에 올리기"는 금지입니다. 오래 안 합칠수록 충돌이 커집니다.

## 5. 충돌이 났을 때

1. 내 작업부터 **커밋**합니다. (커밋해 두면 꼬여도 되돌릴 수 있습니다)
2. 최신 `development`를 받아옵니다.
   ```bash
   git pull origin development
   ```
3. VS Code가 충돌 부분을 표시합니다. 각 부분에서 고릅니다.
   - **Accept Current**: 내 코드 유지
   - **Accept Incoming**: 받아온 코드 유지
   - **Accept Both**: 둘 다 유지 후 직접 정리
4. 실행해서 에러가 없는지 확인합니다.
5. 커밋 → push → PR

모르겠으면 혼자 discard하지 말고 팀 채팅에 물어보세요.

## 6. 마일스톤 (주차 말)

1. **팀장이** `development` → `main`으로 PR을 만듭니다.
2. `main`이 정상적으로 실행되는지 확인하고 팀장이 merge합니다.
3. 1주차 말 · 2주차 말 · 3주차 말 · 발표 전에 한 번씩 합니다.

## 7. 커밋 메시지

`종류: 내용` 형식으로 씁니다. 예) `feat: 답변 검사 API 추가`

| 종류 | 언제 |
|---|---|
| feat | 새로운 기능 추가 |
| fix | 버그 수정 |
| docs | 문서 수정 |
| style | 포맷팅 등 동작에 영향 없는 변경 |
| refactor | 기능 변경 없는 코드 구조 개선 |
| test | 테스트 코드 작성·수정 |
| chore | 빌드, 프로젝트 설정 변경 |
| design | UI 디자인 변경 |

## 8. 절대 올리면 안 되는 것

| 대상 | 대신 둘 곳 |
|---|---|
| `.env`, API 키, DB 비밀번호 | 각자 로컬 `.env` (값은 팀 내부에서 따로 전달) |
| AI Hub 원문 데이터 | 각자 PC, Cloud Storage(서울). 팀원끼리 복사하지 않고 각자 받습니다 ([README 데이터 규칙](../README.md#데이터-규칙-ai-hub)) |
| 수집 데이터, 라벨 데이터 | Cloud Storage(서울) |
| 학습된 모델 파일, FAISS 색인 | Cloud Storage, MLflow |
| 사용자 질문 로그 등 개인정보 | 어디에도 올리지 않기 |

`.gitignore`에 대부분 등록돼 있지만, 커밋 전에 `git status`로 한 번 확인하세요.
**키를 실수로 올렸다면** 파일을 지우는 것만으로는 안 됩니다. 즉시 팀에 알리고 그 키를 재발급하세요.

## 9. 이슈 관리

- 할 일은 GitHub Projects 보드에 **이슈**로 만들고 담당자(Assignee)를 지정합니다.
- PR 설명에 `closes #이슈번호`를 쓰면 merge될 때 이슈가 자동으로 닫힙니다.
