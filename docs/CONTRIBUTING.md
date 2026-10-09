# 협업 규칙

## 1. 브랜치 구조

```
main          발표·제출용. 마일스톤(주차 말)에만 development에서 합칩니다.
development   모두의 작업이 모이는 곳. 항상 실행되는 상태를 유지합니다.
이름          각자 작업 브랜치 (영어, 예: minjun). 여기서만 작업합니다.
```

- `main`, `development`에는 **직접 push하지 않습니다.** 반드시 PR로만 합칩니다.
- 브랜치 이름은 **영어**로 만듭니다. 한글 이름은 터미널·CI에서 깨질 수 있습니다.

## 2. 처음 한 번만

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

## 3. 매일 작업 흐름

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
4. 팀원 1명이 리뷰·승인하면 merge합니다 (Create a merge commit).
5. 같은 내 브랜치에서 계속 작업합니다.

> "다 만들고 한 번에 올리기"는 금지입니다. 오래 안 합칠수록 충돌이 커집니다.

## 4. 충돌이 났을 때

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

## 5. 마일스톤 (주차 말)

1. `development` → `main`으로 PR을 만듭니다.
2. `main`이 정상적으로 실행되는지 확인하고 merge합니다.
3. 1주차 말 · 2주차 말 · 3주차 말 · 발표 전에 한 번씩 합니다.

## 6. 커밋 메시지

`종류: 내용` 형식으로 씁니다. 예) `feat: 공고 추천 API 추가`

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

## 7. 절대 올리면 안 되는 것

| 대상 | 대신 둘 곳 |
|---|---|
| `.env`, API 키, DB 비밀번호 | 각자 로컬 `.env`, AWS Secrets Manager |
| 수집 데이터, 라벨 데이터 | S3 |
| 학습된 모델 파일 | S3, MLflow |
| 이력서 PDF 등 개인정보 | 어디에도 올리지 않기 |

`.gitignore`에 대부분 등록돼 있지만, 커밋 전에 `git status`로 한 번 확인하세요.
**키를 실수로 올렸다면** 파일을 지우는 것만으로는 안 됩니다. 즉시 팀에 알리고 그 키를 재발급하세요.

## 8. 이슈 관리

- 할 일은 GitHub Projects 보드에 **이슈**로 만들고 담당자(Assignee)를 지정합니다.
- PR 설명에 `closes #이슈번호`를 쓰면 merge될 때 이슈가 자동으로 닫힙니다.
