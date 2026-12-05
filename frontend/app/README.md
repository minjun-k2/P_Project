# GuardRail 사용자 모바일 앱

React Native + Expo SDK 58 + TypeScript + Expo Router 초기 프로젝트다.
공식 create-expo-app 5.0.0(create-expo 5.1.10)의 expo-template-default 58.0.36을 사용했다.
React 19.3.0 / React Native 0.88.1은 템플릿의 호환 조합을 유지한다.
추가 모듈은 Expo CLI의 호환 버전 선택으로 설치한다.

Figma U01 시작, U02 로그인, U03 회원가입을 React Native 컴포넌트로 구현했다.
U04는 질문 전송·다중 대화·검사 조회·응급 안내를 제공하는 상담 화면이다. 앱 아이콘은 템플릿 기본 자산이다.
회원·인증·상담 REST API와 실제 백엔드의 M1/M2/근거 결과 조회 계약을 연결했다.
개발 서버의 WORKER_ENABLED=false 및 OpenAI 키 미설정 상태에서는 미연동 안내가 표시된다.
네이티브 Android/iOS 디렉터리와 별도 Git 저장소를 생성하지 않는다.

## Android APK preview 빌드 준비 (2026-12-05)

직접 설치용 APK만 준비한다. Play Store 제출·iOS 배포·실제 EAS 빌드 요청은 이 설정 작업에서 하지 않았다.
Expo SDK 58.1.0 / React 19.3.0 / React Native 0.88.1 / Node 24.22.3 / npm 11.19.1을 유지한다.
EAS CLI는 28.1.1을 사용하며 로컬 의존성이나 전역 패키지로 설치하지 않았다.
아래 `npm run eas` 명령을 사용자가 실행할 때 npx가 해당 CLI를 내려받아 실행한다. sudo는 필요 없다.

`eas.json`의 preview는 `internal`, `developmentClient=false`, Android `buildType=apk`, `image=sdk-58`이다.
Metro나 Expo Go 없이 실행하는 standalone release APK이며 API 서버에는 별도로 연결되어야 한다.
클라우드에서 네이티브 디렉터리를 생성하므로 이 Ubuntu에 Android Studio·SDK·에뮬레이터는 필요 없다.

### 앱 정보와 권한

- 앱 이름 GuardRail, Android 패키지 `kr.gachon.guardrail`, version 1.0.0 / versionCode 1.
- 기존 기본 아이콘·adaptive/monochrome 자산을 유지한다. 템플릿 아이콘이며 최종 브랜드 아이콘은 아직 아니다.
- 스플래시는 기존 흰 배경을 명시했고 별도 이미지를 추가하지 않았다. 기존 화면·인증·상담 코드는 바꾸지 않는다.
- API용 INTERNET을 명시한다. 마이크·카메라·위치·외부 저장소·전화 직접 발신·오버레이 권한을 차단한다.
  119 버튼은 기존 `tel:119` 외부 전화 앱 열기이므로 CALL_PHONE 권한을 추가하지 않는다.
- 로컬 네이티브 설정 확인에서는 INTERNET과 기본 VIBRATE가 남고 위 차단 권한은 제거 대상으로 표시됐다.
- 최종 병합 AndroidManifest와 설치 동작은 실제 APK 빌드 후 확인해야 한다.

### 앱만 업로드하는 방식

이 저장소는 Git 루트와 Expo 앱 루트가 다르고 부모 npm workspace 의존성은 없다.
현재 EAS CLI는 기본 Git 방식에서 저장소 루트의 .easignore만 읽으므로 앱 폴더의 파일만 두고 일반 `eas build`를
실행하면 앱 바깥 파일도 아카이브에 들어갈 수 있다. **반드시 아래 npm 명령을 사용한다.**

`scripts/eas.cjs`는 실행 위치와 무관하게 frontend/app/에서 실행하고,
`EAS_NO_VCS=1`, 절대경로 `EAS_PROJECT_ROOT=frontend/app/`를 지정한다.
No VCS 경고는 이 의도적인 앱 전용 업로드 방식 때문이다. 부모 Git 저장소는 유지되며 새 Git 저장소를 만들지 않는다.
백엔드 비밀 환경변수도 CLI 자식 프로세스에 전달하지 않는다.

`.easignore`는 앱 소스·자산·빌드 스크립트·설정·package-lock.json만 허용한다.
루트 backend/, ai/, infra/, 관리자/웹, 루트 .env와 Git 이력은 업로드 범위 바깥이다.
앱 안의 모든 .env 계열, node_modules/, .expo/, dist/, 테스트·문서, 서명 키·인증 파일·APK 산출물도 제외한다.
허용 경로 아래에 외부 폴더를 가리키는 심볼릭 링크나 비밀정보를 새로 추가하지 않는다.

### 사용자가 진행할 계정·프로젝트·주소 설정

```bash
source "$HOME/.nvm/nvm.sh"
cd /home/hyungjin/P_Project/frontend/app
nvm use
npm run eas -- login
npm run eas -- whoami
npm run eas -- init
```

Expo 계정 또는 팀 소유 프로젝트를 선택한다. init이 연결하는 owner/extra.eas.projectId는 사용자 계정에 맞춰
기록해야 하므로 임의 값을 넣지 않았다. 기존 팀 프로젝트가 있다면 새로 만들지 말고 연결한다.
Google Play 개발자 계정은 필요 없다. 빌드 전 Expo 계정의 무료 할당량·현재 플랜을 확인하고 유료 업그레이드는 하지 않는다.

배포 담당자가 확정한 **스마트폰에서 접근 가능한 HTTPS API 주소**를 preview 환경에만 등록한다.
GCP 주소를 임의로 만들지 않았으며 현재 Windows SSH 중계용 .env.local도 업로드·참조하지 않는다.

```bash
read -r -p "확정된 HTTPS 백엔드 주소: " GUARDRAIL_API_URL
EXPO_PUBLIC_API_BASE_URL="$GUARDRAIL_API_URL" npm run check:apk-env
npm run eas -- env:set --name EXPO_PUBLIC_API_BASE_URL --value "$GUARDRAIL_API_URL" --environment preview --visibility plaintext
unset GUARDRAIL_API_URL
```

EXPO_PUBLIC_API_BASE_URL은 APK에 공개되는 **서버 주소**다. OpenAI 키·DB 암호·JWT 서명 키·워커/학습 키를
Expo 프로젝트/계정 환경변수로 등록하거나 EXPO_PUBLIC_로 만들지 않는다. 로그인 후 사용자의 Refresh Token을
SecureStore에 보관하는 기존 동작과 서버의 JWT 서명 키는 별개다.
프로필의 EXPO_NO_DOTENV=1이 로컬 .env.local 혼입을 막고, EAS pre-install 훅이 주소 누락·HTTP·localhost·
인증정보/쿼리가 포함된 URL·허용하지 않은 EXPO_PUBLIC_ 변수를 거부한다. 주소 값은 로그에 출력하지 않는다.
현재 APK는 HTTPS를 전제로 하며 임시 개발 HTTP를 위해 cleartext 정책을 완화하지 않는다.

### 업로드 확인 후 빌드

로그인·연결 후 먼저 로컬 아카이브를 확인한다. archive 단계는 클라우드 빌드를 시작하지 않는다.
출력 폴더는 존재하지 않는 경로로 지정하고 소스·lockfile·설정이 포함되고 .env·키·백엔드 파일이 없는지 확인한다.

```bash
npm run eas -- build:inspect --platform android --profile preview --stage archive --output /tmp/guardrail-apk-archive

# 아래 명령은 실제 클라우드 빌드를 요청한다. 준비 완료 후 사용자가 직접 실행한다.
npm run build:apk
```

첫 빌드에서 Android 서명 키를 요청하면 EAS의 새 keystore 생성/관리를 선택할 수 있다.
이후 업데이트 설치에는 같은 패키지명과 같은 서명 키를 유지해야 한다. 키를 소스에 저장하지 않는다.
빌드 성공 후 EAS가 제공하는 APK 링크를 Android에서 열어 다운로드하고 해당 앱의 외부 앱 설치를 허용한다.
APK가 없으므로 이번 준비 단계에서 실제 클라우드 컴파일·최종 APK 검사·실기기 설치 성공을 검증한 것은 아니다.
API 주소는 빌드 시 번들에 들어가므로 주소를 바꾸면 APK를 다시 빌드해야 한다(OTA 업데이트는 설정하지 않음).

현재 권장 패키지 검사에는 `expo@~58.1.1`, `expo-router@~58.0.34` 패치 권고 2건이 있다.
기존 58.1.0 / 58.0.33과 lockfile은 유지했다. 새 라이브러리를 설치하지 않았고 이 검사를 통과했다고 보고하지 않는다.
이 두 권고와 실제 네이티브 컴파일 결과는 첫 클라우드 빌드 전에 함께 확인한다.

로컬 준비 검증: TypeScript 통과, 빌드 주소 검증 9개 사례 통과, 네이티브 설정 조회 통과,
업로드 후보 58개(약 1.37MB)의 필수 입력·제외 규칙·심볼릭 링크 확인 통과.
실제 백엔드 .env 비밀값과 업로드 후보/Android 번들 간 일치 항목은 0개였다.
Android 번들은 저장하지 않는 합성 주소를 프로세스에만 주입해 /tmp에서 생성했고 개발용 주소 혼입도 없었다.
EAS 계정 인증이 필요한 실제 build:inspect, 클라우드 빌드, 최종 APK 검사는 수행하지 않았다.

공식 참고:
[APK 프로필](https://docs.expo.dev/build-reference/apk/),
[업로드·No VCS](https://docs.expo.dev/build-reference/project-upload/),
[.easignore 기준 경로](https://docs.expo.dev/build-reference/easignore/),
[SDK별 빌드 이미지](https://docs.expo.dev/build-reference/infrastructure/),
[EAS 환경변수](https://docs.expo.dev/eas/environment-variables/usage/).

## 설치 및 실행

```bash
export NVM_DIR="$HOME/.nvm"
. "$NVM_DIR/nvm.sh"
cd /home/hyungjin/P_Project/frontend/app
nvm use
npm ci

# 이 4 GB VM에서는 Metro 하나와 작업자 1개로 개발한다.
NODE_OPTIONS=--max-old-space-size=768 npm start
```

시작 명령은 Expo Go, localhost 주소, TCP 8081 포트, 작업자 1개를 사용한다.
Ubuntu에서는 iOS Simulator나 Android 에뮬레이터를 실행하지 않는다.

## 검사

```bash
npm run typecheck
npm run test:auth
npm run test:consultation
npm run test:results
npm run test:paste
npm run test:management
npm run check:packages
npx --yes expo-doctor
NODE_OPTIONS=--max-old-space-size=768 npm run export:mobile
```

번들 검증은 Android·iOS JavaScript/Hermes 산출물 생성이다. APK/IPA 빌드나 실기기 실행을 뜻하지 않는다.
node_modules/, .expo/, dist/, .env.local, 생성 타입 파일은 Git에서 제외하고 package-lock.json은 유지한다.

## iPhone과 개발망 연결

기존 SSH 중계 및 Expo Go 연결을 그대로 사용한다. 이번 변경의 화면·키보드·기기 보안 저장소 동작은
iPhone에서 직접 확인해야 한다. 실행 중인 Metro를 이 작업에서 종료하거나 재시작하지 않는다.

Expo 로그인은 사용자가 직접 수행한다. iPhone Expo Go와 같은 계정을 사용한다.

```bash
npx expo login
```

Windows와 iPhone이 같은 사설망에 있을 때, Windows에서 SSH 중계를 구성할 수 있다.
아래 IP와 사용 가능한 Windows 포트를 먼저 확인한다. 외부 공개 터널은 사용하지 않는다.

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L <WINDOWS_LAN_IP>:48081:127.0.0.1:8081 hyungjin@192.168.65.131
```

Ubuntu 앱 디렉터리에서 Windows 중계 주소를 광고한다.

```bash
EXPO_PACKAGER_PROXY_URL=http://<WINDOWS_LAN_IP>:48081 NODE_OPTIONS=--max-old-space-size=768 npm start
```

Windows 방화벽은 필요한 포트와 iPhone 주소로 제한한다. QR에 광고되는 주소는 Windows 중계 주소여야 한다.
백엔드 API 주소는 Metro 주소와 별개다. Windows 48080 → SSH → Ubuntu 127.0.0.1:38080 중계를 사용한다.
MariaDB 33308은 모바일 앱 중계 대상이 아니다.

`.env.local`의 `EXPO_PUBLIC_API_BASE_URL`에 개발용 백엔드 중계 주소만 설정한다. 이 파일은 Git에서 제외된다.
Expo Go에서 전체 Reload하여 변경을 확인한다. Expo 공식 문서에 따르면 환경변수 변경에도 CLI 재시작은 필요하지 않다.
연결 중계가 끊겼다면 기존 SSH 세션 상태를 먼저 확인한다.

## 폴더 역할

- src/app/: Router 경로와 레이아웃.
- src/components/: Safe Area, 키보드·스크롤, 버튼·입력창·체크박스·헤더.
- src/theme/: Figma 기반 공통 색상·글꼴 크기·간격·곡률.
- src/api/: fetch 클라이언트, 실제 snake_case API 타입·호출.
- src/auth/: Context, 세션·동시 갱신 관리, SecureStore 어댑터, 입력 검증.
- src/content/: 설계서 기반 필수·선택 동의 요약.
- tests/: 가상 전송 단위 검증과 명시적으로 실행하는 실제 백엔드 검증.

Access Token은 메모리에만 보관한다. 로그인 상태 유지를 선택한 경우에만 Refresh Token을
SecureStore에 보관하고, 복구·갱신 때 교체한다. 선택하지 않으면 두 토큰 모두 메모리에만 둔다.
비밀번호·사용자 프로필·Access Token은 영구 저장하지 않는다. 로그아웃 때 메모리와 저장소를 비운다.
앱 전용 .env.local에는 공개 API 주소만 두고, 저장소 루트 .env를 복사하지 않는다.
EXPO_PUBLIC_ 변수는 앱 번들에 공개되므로 DB 비밀번호·JWT 서명 키·OpenAI 키·내부 워커 키를 넣지 않는다.

## 인증 화면·검증 범위

- [Figma 원본](https://www.figma.com/design/INh8GJ10SAzKgE4QNLDxBg/?node-id=0-1): U01 `19:22`, U02 `19:23`, U03 `19:24`.
- 원본은 각 화면이 이미지 레이어 한 개다. 이미지를 앱에 삽입하지 않고 시스템 글꼴과 가변 레이아웃으로 재현했다.
  정확한 폰트·간격을 개별 레이어에서 추출할 수 없어 토큰 값은 스크린샷 기준 근사치다.
- U01 등급 카드를 응급 확인·위험 표현·의료 근거 소개로 변경했다. AI 미연동과 진단·처방 한계를 표시한다.
- U03 동의 보기에는 설계서 122~127p 및 현재 백엔드 정책의 요약만 제공한다. 정식 법률 문서는 아직 미확정이다.
- 사용 API: `GET /api/users/login-id-availability`, `POST /api/users`, `POST/PUT/DELETE /api/auth/tokens`, `GET /api/users/me`.
- 인증 요청의 `401/607`에만 갱신·재전송을 최대 1회 한다. 동시 갱신은 하나의 Promise를 공유한다.
  가입·로그인 실패는 자동 재시도하지 않는다. 구현되지 않은 화면은 노출하지 않는다.
- `npm run test:auth`는 Node 24의 TypeScript 변환 기능으로 동작하며 실기기 SecureStore 검증을 대신하지 않는다.

실제 API 검증을 다시 할 때만 아래 명령을 실행한다. 실행 중인 `guardrail-db`의 Docker 접근 권한이 필요하다.
무작위 가상 계정 한 개로 검증하고, `finally`에서 이번 계정의 ID·아이디로 한정하여 정리한다.
DB 환경변수는 컨테이너 내부에서만 사용하고 앱이나 출력에 복사하지 않는다.

```bash
node --experimental-transform-types tests/auth-backend.mjs
```

실기기에서 확인할 항목:

1. 시작 → 로그인·가입 이동, 작은 화면·키보드·스크롤·OS Safe Area.
2. 중복 확인 뒤 아이디 변경 시 재확인, 필수 4개 동의와 선택 저장 동의의 독립 동작.
3. 실제 가입·실패 안내·로그인·닉네임·로그아웃.
4. 상태 유지 미선택 후 앱 프로세스 종료·재실행 시 로그인 해제.
5. 상태 유지 선택 후 프로세스 종료·재실행 시 인증 복구, 로그아웃 후 복구되지 않는지 확인.

공용 Wi-Fi의 개발용 HTTP에는 가상 정보만 입력한다. 모델과 OpenAI가 준비되지 않은 개발 환경에서는
AI 답변·모델 확률·근거를 만들지 않고 실제 서버의 미연동 상태를 표시한다.

## 건강 상담 UI와 공개 API (2026-12-01)

- Figma 페이지 `107:2`: U04 `107:34`, U05 `107:68`, U06 `107:102`, U07 `107:163`, U08 `107:216`,
  U09 `107:269`, U10 `107:327`, U10B `109:227`, U11 `107:389`, U11B `107:423`를 직접 조회했다.
- U06~U08은 같은 채팅 말풍선·문장 분석 컴포넌트를 쓴다. 근거 및 응급 확률 상세는 모달로 제공한다.
  붙여넣기는 아래 별도 화면으로 연결하며, 미지원 신고 접수·진료과 추천 버튼은 추가하지 않았다. 기록·설정은 아래 항목을 참고한다.
- `POST /api/consultations`와 `POST /api/consultations/{sessionId}/messages`에는 `{question}`만 보낸다.
  `GET /api/checks/{checkId}`로 실제 검사 상태를 확인한다. 기존 Context 및 `SessionManager.request`의 JWT 갱신을 재사용한다.
- 현재 서버는 POST 202에도 `FAILED / UNCHECKED / AI_NOT_CONNECTED`로 끝난다. 접수를 실제 AI 작업 대기로 표시하지 않는다.
  최초 GET 한 번으로 결과를 확인하고, QUEUED/RUNNING인 경우에만 1.5초 간격·자동 조회당 최대 40회 조회한다.
  워커 환경의 processing으로 답변 생성·작업 대기·임대 중·늦은 M1 대기를 구분한다.
  ANSWER가 먼저 완료되어도 RUNNING이면 계속 조회하며, 자동 조회 종료 후에는 같은 검사 ID의 수동 재조회를 제공한다.
  화면 이탈·백그라운드 전환 시 HTTP 요청과 타이머를 중단하고 복귀 시 기존 검사 ID를 GET으로만 조회한다.
- 네트워크가 끊긴 POST는 접수 여부가 불확실하므로 자동 재전송하지 않는다. GET 실패 시에만 같은 검사 ID의 수동 조회를 제공한다.
  서버의 검사 재시도 POST API는 현재 미지원이므로 호출하지 않는다.
- 저장 미동의/마스킹 실패로 세션 ID가 null이면 다음 질문도 새 상담 POST를 쓴다. 앱 화면의 여러 질문은 메모리에만 보관한다.
  서버에 이전 대화 맥락을 새로 전송하지 않으며, 현재 API만으로 미동의 사용자의 서버 측 다중 대화 맥락을 보장하지 않는다.
  새 상담은 로컬 화면만 비우며 저장된 서버 기록을 삭제하지 않는다. 앱 종료·로그아웃·화면 해제 시 로컬 대화를 보관하지 않는다.
- 응급 안내는 답변보다 앞에 고정한다. 마스킹/검사 실패, 후속 GENERAL/null 응답, 429/616 오류에도 이전 안내를 하향하지 않는다.
  공통 클라이언트는 오류의 검증된 emergency와 Retry-After만 추가 보존한다. 본문·원문·토큰을 로그나 영구 저장소에 기록하지 않는다.
- **공개 REST와 내부 워커 JSON은 별개다.** `src/api/check-result.ts`는 `WorkerResultReader`의 공개 응답 타입이다.
  `toCheckView`가 `emergency.probs/alert/threshold/model_level`, `scope`, `thresholds`, `combined_flag`,
  `care_advice`, `processing`, `truncated` 및 `sentences[].risk/evidence`를 화면 데이터로 매핑한다.
  `emergency.level`은 서버의 최종 안내이며 `model_level`은 최대 확률 분류일 뿐이다. 119 안내는 서버 안내 또는 alert를 따른다.
  서버 규칙 적중을 100%로 바꾸거나 final_grade·M2_SCORE·BM25 점수를 확률로 사용하지 않는다.
- U06~U08의 문장별 위험 가능성은 `1 - risk.probs.SAFE`다. 강조·결합 경고는 `flagged`·`combined_flag`를 그대로 사용한다.
  모델이 적용한 M1 기준값과 M2 유형별 기준값을 상세에서 표시하며 앱이 기준값을 재적용해 판정을 바꾸지 않는다.
  M1 확률 세 개·5종 위험 확률·근거 판정 확률은 유효한 분포가 제공될 때만 표시한다. 누락 값을 0으로 채우지 않는다.
- `SentenceAnalysis.start/end`는 **UTF-16 코드 단위, end 미포함**이다. JavaScript의 `slice`를 사용한다.
  모든 문장의 정수 위치·범위·겹침·surrogate pair 경계·원문 일치를 확인한다. 표시 답변이 다르거나 위치 단위가 없으면
  본문 강조를 생략하며 위치를 추정하거나 텍스트를 다시 검색해 보정하지 않는다. 한글·이모지·줄바꿈을 테스트한다.
  워커 계약에서 답변이 명시적으로 null이면 기록의 이전 답변으로 복원하지 않는다.
- 의료 근거 텍스트는 서버가 표시 허용한 원문만 `EvidenceItem.textVisible=true`와 함께 넘겨야 한다.
  공개 응답의 `show_text===true`만 허용하며 그 외 텍스트는 어댑터에서 버린다. `evidence_id`·출처·허용 문단·BM25 점수를 표시한다.
  서버는 별도의 근거 제목 필드를 제공하지 않으므로 제목을 생성하지 않는다. SUPPORT/CONTRADICT/NOT_FOUND/null,
  근거 결과 미제공·검색 근거 없음·판정 미제공을 구분한다. BM25 검색 점수나 근거 일치 판정으로 진단·종합 등급을 만들지 않는다.
- OUT·UNCHECKED·실패는 안전 판정이 아니다. combined_flag 경고와 잘림 안내는 별도로 유지한다.
  늦은 응급 안내도 고정 배너에 반영하며 상세 시트를 열어둔 상태에서도 최신 조회 결과를 표시한다.
  화면 이탈·백그라운드에서는 기존 HTTP 취소/타이머 정지 정책을 유지한다. 자동 조회 종료·앱 종료 이후의 백그라운드 알림/SSE는 없다.
- `npm run test:consultation`은 가상의 전송·표시 데이터로 계약·동시 전송·폴링·취소·응급 유지·위험 확률 계산을 검증한다.
  `npm run test:results`는 공개 응답 fixture로 M1/M2/BM25·OUT·부분 완료·UTF-16·원문 제한·수동 재조회를 검증한다.
  테스트 데이터는 앱 코드에 연결되지 않는다. iPhone의 키보드·전화 앱·실제 네트워크 검증은 별도로 수행한다.

## 상담 기록과 사용자 설정 (2026-12-01)

붙여넣기 검사는 상담 기록과 별도로 관리한다. 상담 메뉴의 **다른 AI 답변 검사**에서 U12/U13 화면으로 이동한다.
질문(선택, 최대 1,000자)·외부 답변(필수, 최대 5,000자)·AI 이름(선택, 50자)을 입력하고 직접 검사 요청한다.
TextInput의 네이티브 길게 누르기 메뉴로 붙여넣을 수 있다. 클립보드 읽기 권한이나 자동 수집 코드는 없다.

- POST `/api/paste-checks`, 기존 GET `/api/checks/{id}`를 사용한다. `PasteFlow`는 기존 `Conversation`의
  폴링·취소·네트워크 오류·응급 유지 로직을 재사용하며 OpenAI를 호출하지 않는다.
- 결과는 기존 `ChatTurnView`/M1/근거 상세를 쓰고 외부 AI의 답변임을 표시한다. 서버의 마스킹 답변만 강조한다.
  원래 입력 답변을 검사 결과 대신 표시하거나, 서버가 null로 보낸 답변을 복원하지 않는다.
- GET `/api/paste-checks`와 DELETE `/api/paste-checks/{id}` 및 `?confirm=true`로 기록을 별도 조회·정리한다.
  현재 동의를 끄는 것과 이전 저장 기록을 삭제하는 것은 별개다. 상담 대화로 변환하거나 이어서 질문하지 않는다.
- 현재 워커 비활성 환경에서는 미검사 안내만 나온다. 질문 없는 입력은 기존 워커의 M1 재실행·범위 판단 제약 때문에
  활성 환경에서도 `QUESTIONLESS_WORKER_UNSUPPORTED`로 끝난다. 임의의 질문을 만들지 않으며 응급 단어 안내는 유지한다.
- Figma U12 `108:265`, U13 `108:290`을 직접 확인했다. 질문 선택 여부·길이·저장 정책·원문 AI 이름·별도 기록 기능을 덧붙였다.
  디자인의 예시 답변/확률/GuardRail 의료 안내와 미지원 신고 버튼은 서비스 데이터로 넣지 않는다.
- `npm run test:paste`는 모의 API로 입력·단독 검사·진행/완료/OUT·UTF16·기록·취소·네트워크 불확실 상태를 검증한다.
  실기기의 시스템 붙여넣기 메뉴·키보드·Safe Area·전화 앱 전환은 사용자가 별도로 확인해야 한다.

- Figma U15 `108:381`, U16 `108:418`, U17 `108:465`, U18 `108:500`, U19 `19:40`, U20 `108:525`를 직접 조회했다.
  채팅 메뉴의 기록 패널과 기록 메뉴 시트, 설정, 비밀번호 변경, 탈퇴 확인을 네이티브 컴포넌트로 구성한다.
- `GET /api/consultations?page=0&size=20`부터 20개씩 조회한다. 고정 우선·최근 수정순이며 서버의 `last_grade`는 표시하지 않는다.
  서버는 검색·전체 개수를 지원하지 않는다. 검색은 **불러온 기록의 제목**에만 적용하며, 더 불러오기로 범위를 넓힌다.
- `GET /api/consultations/{id}`의 마스킹된 USER/AI/SYSTEM 메시지를 메모리에서 복원한다.
  기존 검사 ID는 `GET /api/checks/{id}`로 확인하며 실제 저장된 답변이 있으면 보존한다. 응급 안내를 하향하지 않는다.
  현재 서버에는 AI 답변이 없으므로 답변·확률·의료 근거를 만들지 않는다. 후속 질문은 기존 세션의 메시지 POST를 사용한다.
- `PUT /api/consultations/{id}`의 `{title}` / `{pinned}`로 제목(1~40자), 고정/해제를 변경한다.
  제목 변경 후 목록을 재조회해 서버가 가린 제목만 사용한다. `DELETE /api/consultations/{id}` 및
  `DELETE /api/consultations?confirm=true`는 확인 창을 거친다. 삭제 성공 시 열려 있는 해당 대화도 지우고 늦은 응답을 무시한다.
- `GET /api/users/me`, `PUT /api/users/me`의 `{nickname}` / `{save_history}`를 연결한다.
  저장 설정 해제는 기존 기록 삭제와 별개다. 저장 미동의여도 과거 동의 시 저장한 기록은 조회할 수 있다.
  새 질문의 실제 저장 여부와 개인정보 가림은 기존 서버 정책을 따른다. 질문/기록은 SecureStore 등 기기 영구 저장소에 저장하지 않는다.
- `PUT /api/users/me/password`의 `{current_password,new_password}` 및 `DELETE /api/users/me`의 `{password}`를 연결한다.
  일반 회원 비밀번호는 8~20자·문자 종류 2개 이상이며, 관리자 등 계정별 정확한 규칙은 서버가 적용한다.
  성공 시 서버가 토큰을 폐기하므로 추가 갱신·로그아웃 요청 없이 메모리와 SecureStore를 지운다.
  전송 후 네트워크 오류로 처리 여부가 불확실해도 로컬 로그인을 해제하며 자동 재요청하지 않는다.
  현재 비밀번호 오류(608)·지원하지 않는 역할의 탈퇴(609)에는 인증 상태를 유지하고 실제 오류를 표시한다.
- 신고 조회 API는 아직 없다. U18은 조회 미지원 안내만 표시하며 신고 건수·상태·예시 신고를 생성하지 않는다.
  약관/개인정보 안내는 기존 설계서 기반 시연용 요약으로, 공식 법률 문서가 아님을 명시한다.
- `npm run test:management`는 가상 전송으로 기록 계약·페이지·검색·마스킹된 제목 반영·삭제 취소 경쟁·이전 대화 복원·
  프로필 갱신 경쟁·비밀번호 변경/탈퇴 후 토큰 정리 및 실패 처리를 검증한다. 실제 서버 CRUD나 실기기 UI 검증을 대신하지 않는다.

실기기 추가 확인:

1. 좌측 메뉴 → 목록/더 불러오기/제목 검색 → 이전 상담 열기 → 후속 질문 전송.
2. 제목 변경(개인정보 입력 금지), 고정/해제, 개별 삭제와 전체 삭제의 취소/확인.
3. 닉네임 변경 및 상담 저장 토글 변경 후 서버 설정 유지. 저장 해제 후 새 질문이 저장되지 않고 기존 기록은 남는지 확인.
4. 비밀번호 오류/변경 후 재로그인, 로그아웃 후 자동 복구되지 않는지 확인. 탈퇴는 전용 가상 계정으로만 확인.
5. iOS/Android Safe Area·키보드·기록 메뉴 시트·탈퇴 시트·뒤로 가기 및 백그라운드 복귀.
6. 네트워크 끊김·토큰 만료 시 오류 안내, 기존 응급 안내 유지, 미지원 신고/AI 결과가 실제 결과로 표시되지 않는지 확인.

## 초기 검증 기록 (2026-11-29)

- TypeScript 검사 및 Expo 패키지 호환성 검사 통과.
- Expo Doctor 20/20 통과.
- Android·iOS Hermes 번들 생성 통과 (약 2.4 MB / 2.5 MB).
- 기본 npm start로 Metro의 127.0.0.1:8081 바인딩 확인.
- /status 및 Android·iOS 매니페스트 HTTP 200, 앱 이름 GuardRail·SDK 58.0.0 확인.
- 검증 후 Metro 종료. 사용자 Expo 로그인·SSH 중계·실제 iPhone 실행은 수행하지 않음.
- SDK 58 CLI에서는 --offline과 --localhost를 함께 지정할 수 없으므로 npm start에 --offline을 덧붙이지 않는다.

## 공식 문서

- https://docs.expo.dev/more/create-expo/
- https://docs.expo.dev/versions/latest/
- https://expo.dev/go
- https://docs.expo.dev/versions/latest/sdk/securestore/
- https://docs.expo.dev/more/expo-cli/#server-url
