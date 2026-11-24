"""질환 동의어 사전: 헬스케어 질의응답의 질환명(일상 용어) → 근거 문서에 쓰이는 의학 용어.

왜 하나: 1차 분석(데이터분석_보고서.md 4절)에서 질환 583개 중 66개는 국문 근거 문서에서 이름이 한 번도 안 나왔다.
대부분 '이석증·주걱턱·쥐젖'처럼 일상 용어라서, 의학 문서는 다른 이름('양성 발작성 체위성 현훈', '하악 전돌증',
'연성 섬유종')을 쓴다. M3가 근거를 찾을 때 이 사전으로 검색어를 넓히면 '근거 없음'이 줄어든다.

어떻게 만들었나:
  1. 후보 모으기 : 헬스케어 답변 안의 '○○는 △△라고도 합니다', '(△△)' 표현 + 의학 용어 지식으로 후보를 적었다
                  (답변 데이터는 AI로 늘린 문장이 섞여 틀린 이름도 있어서, 그대로 쓰지 않고 후보로만 썼다)
  2. 관계 표시   : 같은 말(동의어) / 넓은 말(상위 질환, 근거가 일반적) / 관련 말(같은 질환은 아님)
  3. 문서로 검증 : 국문 근거 문서 55,965건에서 실제로 나오는 문서 수를 센다. 0건이면 사전에서 뺀다
  4. 효과 측정   : 같은 말만 썼을 때, 넓은 말까지 썼을 때 근거 문서가 있는 질환·질문 비율이 얼마나 느는지 센다

실행: python ai/collector/build_disease_synonyms.py  (먼저 build_tables.py healthqa medknow → eda.py link)
입력: data/interim/medknow_docs.parquet, healthqa_answers.parquet, data/stats/disease_doc_coverage.csv(eda.py link가 만듦)
출력: data/stats/disease_synonyms.csv (사전 표. 사전 내용 자체는 이 코드의 SYNONYMS·SYNONYMS_FEW)
      data/stats/stats_synonyms.json (효과 수치)
주의: 사전은 Claude가 후보를 적고 문서로 검증한 것이다. 의학적으로 맞는지는 팀·멘토 검토가 필요하다.
"""
import bisect
import json
import os
import re

import pandas as pd

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json·csv
INTERIM = os.path.join(DATA_DIR, "interim")
OUT_DIR = STATS_DIR

SAME, BROAD, RELATED = "같은 말", "넓은 말", "관련 말"

# 질환명(데이터에 적힌 그대로) → [(의학 용어, 관계), ...]
# 띄어쓰기는 검색할 때 무시하므로 아무렇게나 써도 된다
SYNONYMS = {
    "거북목 증후군": [("일자목", SAME), ("일자목 증후군", SAME), ("전방 머리 자세", SAME), ("경추 전만 소실", RELATED)],
    "매복 사랑니": [("매복치", SAME), ("매복 지치", SAME), ("제3대구치", BROAD), ("사랑니", BROAD)],
    "아킬레스 건 파열": [("아킬레스힘줄 파열", SAME), ("아킬레스건 손상", SAME), ("아킬레스건", BROAD)],
    "이석증": [("양성 발작성 체위성 현훈", SAME), ("양성 돌발성 두위 현훈", SAME), ("양성 발작성 두위 현기증", SAME),
             ("BPPV", SAME), ("이석", BROAD), ("현훈", BROAD)],
    "선천성 편평발": [("편평발", SAME), ("편평족", SAME), ("평발", SAME)],
    "칸디다성 구내염": [("아구창", SAME), ("구강 칸디다증", SAME), ("칸디다증", BROAD)],
    "쥐젖": [("연성 섬유종", SAME), ("섬유상피 용종", SAME), ("피부꼬리", SAME), ("물렁섬유종", SAME)],
    "냉방병": [("레지오넬라증", RELATED), ("빌딩 증후군", RELATED)],
    "편도결석": [("편도 결석", SAME), ("편도석", SAME), ("편도선 결석", SAME), ("편도와", RELATED)],
    "주걱턱": [("하악 전돌증", SAME), ("하악 돌출증", SAME), ("3급 부정교합", SAME), ("반대교합", SAME), ("부정교합", BROAD)],
    "내향성 손발톱": [("내향성 발톱", SAME), ("내성 발톱", SAME), ("내향성 손톱", SAME), ("조갑 함입", SAME), ("함입 발톱", SAME)],
    "돌출입": [("양악 전돌증", SAME), ("양악 돌출증", SAME), ("2급 부정교합", RELATED), ("부정교합", BROAD)],
    "손목 수근관 증후군": [("수근관 증후군", SAME), ("손목터널 증후군", SAME), ("손목굴 증후군", SAME), ("팔목터널증후군", SAME)],
    "승모판 기능부전": [("승모판 역류", SAME), ("승모판 폐쇄부전", SAME), ("승모판막 역류", SAME), ("승모판 부전", SAME),
                  ("판막 질환", BROAD)],
    "아스퍼거 증후군": [("아스퍼거 장애", SAME), ("아스퍼거", SAME), ("자폐 스펙트럼 장애", BROAD), ("자폐스펙트럼", BROAD)],
    "춘곤증": [("만성 피로", RELATED), ("주간 졸림", RELATED)],
    "옻 중독": [("옻나무 피부염", SAME), ("옻 피부염", SAME), ("옻나무", SAME), ("접촉 피부염", BROAD), ("접촉피부염", BROAD)],
    "외반슬": [("X자 다리", SAME), ("외반 무릎", SAME), ("슬외반", SAME), ("외반 슬관절", SAME)],
    "모공성 각화증": [("모공 각화증", SAME), ("모낭 각화증", SAME), ("모공각화증", SAME)],
    "박테리아성 뇌수막염": [("세균성 수막염", SAME), ("세균성 뇌수막염", SAME), ("수막구균", RELATED), ("수막염", BROAD)],
    "인유두종 바이러스 감염증": [("인유두종바이러스", SAME), ("사람유두종바이러스", SAME), ("인간유두종바이러스", SAME),
                       ("HPV", SAME), ("생식기 사마귀", RELATED), ("곤지름", RELATED)],
    "노로바이러스 장염": [("노로바이러스", SAME), ("바이러스성 위장관염", BROAD), ("바이러스 장염", BROAD)],
    "VDT 증후군": [("컴퓨터 시각 증후군", SAME), ("영상단말기 증후군", SAME), ("안구건조증", RELATED)],
    "두개 유합증": [("두개골 조기 유합증", SAME), ("두개골 유합증", SAME), ("두개골조기유합", SAME)],
    "자궁 상피 내 암종": [("자궁경부 상피내암", SAME), ("상피내암", BROAD), ("자궁경부 상피내 종양", SAME), ("자궁경부암", BROAD)],
    "발육부전성 좌심 증후군": [("좌심 형성 부전 증후군", SAME), ("좌심형성부전", SAME), ("좌심저형성", SAME),
                     ("좌심실 형성부전", SAME), ("선천성 심장병", BROAD)],
    "급성 질염": [("질염", BROAD), ("세균성 질증", RELATED), ("칸디다 질염", RELATED), ("트리코모나스 질염", RELATED)],
    "뇌하수체 기능 항진": [("말단 비대증", RELATED), ("거인증", RELATED), ("쿠싱병", RELATED), ("프로락틴종", RELATED),
                    ("고프로락틴혈증", RELATED), ("뇌하수체 선종", RELATED)],
    "뇌하수체 양성 및 악성 신생물": [("뇌하수체 선종", SAME), ("뇌하수체 종양", SAME), ("뇌하수체 샘종", SAME)],
    "신경성 폭식증": [("폭식증", SAME), ("신경성 과식증", SAME), ("폭식장애", RELATED), ("섭식장애", BROAD), ("식이장애", BROAD)],
    "배란통": [("배란기 통증", SAME), ("중간통", SAME), ("배란 통증", SAME)],
    # '옴'은 이름이 한 글자라 1차 분석(2글자 이상만 검색)에서 빠졌다. 이름 그대로도 찾는다
    "옴": [("옴", SAME), ("옴진드기", SAME), ("옴 진드기", SAME), ("개선충", SAME)],
    "대장의 양성 종양": [("대장 용종", SAME), ("대장 선종", SAME), ("대장 폴립", SAME), ("결장 용종", SAME)],
    "히스테리성 인격장애": [("연극성 성격장애", SAME), ("연극성 인격장애", SAME), ("히스테리성 성격장애", SAME)],
    "방실 중격 결손": [("방실중격결손", SAME), ("심내막상 결손", SAME), ("방실관 결손", SAME), ("심방중격결손", RELATED),
                 ("심실중격결손", RELATED)],
    # '담도 폐쇄'는 어른의 담도 막힘(약 설명서의 금기 등)에도 쓰여 같은 말로 보지 않음
    "선천성 담관 폐쇄증": [("선천성 담도 폐쇄증", SAME), ("담도 폐쇄증", SAME), ("담관 폐쇄증", SAME), ("카사이 수술", RELATED),
                 ("담도 폐쇄", RELATED)],
    "조류 인플루엔자 인체감염증": [("조류 인플루엔자", SAME), ("조류독감", SAME), ("H5N1", SAME), ("인플루엔자", BROAD)],
    "영아 비대성 유문협착증": [("비후성 유문 협착증", SAME), ("비대성 유문 협착", SAME), ("유문 협착증", BROAD),
                     ("유문협착", RELATED)],  # '유문협착'은 어른의 위 출구 막힘(약 금기)에도 쓰임,
    "반사회성 인격장애": [("반사회성 성격장애", SAME), ("품행장애", RELATED)],
    "팔로 사 징후": [("팔로 4징증", SAME), ("팔로사징증", SAME), ("활로 4징증", SAME), ("팔로4징", SAME), ("활로씨 4징후", SAME)],
    "자궁 경부의 이형성증": [("자궁경부 이형성증", SAME), ("자궁경부 이형성", SAME), ("자궁경부 상피내 종양", SAME),
                     ("자궁경부 전암", SAME)],
    "반코마이신 내성 장알균 감염증": [("반코마이신 내성 장구균", SAME), ("반코마이신내성장알균", SAME), ("VRE", SAME),
                         ("장알균", BROAD), ("장구균", BROAD)],
    "자폐증 / 자폐 스펙트럼 장애": [("자폐증", SAME), ("자폐 스펙트럼 장애", SAME), ("자폐스펙트럼", SAME)],
    "자궁내막 이상증식증": [("자궁내막 증식증", SAME), ("자궁내막증식증", SAME), ("자궁내막 과증식", SAME)],
    "과숙아": [("과숙 신생아", SAME), ("과숙 임신", RELATED), ("지연 임신", RELATED), ("만기 임신", RELATED)],
    "난소, 난관 이상": [("난소 질환", BROAD), ("난관 질환", BROAD), ("난관 폐쇄", RELATED), ("난소 기능 부전", RELATED)],
    "자궁 발육부전": [("자궁 형성 부전", SAME), ("자궁 저형성", SAME), ("뮐러관 기형", RELATED), ("자궁 기형", BROAD)],
    "간세포성 암종": [("간세포암", SAME), ("간세포암종", SAME), ("간암", BROAD)],
    "생식선 및 생식 세포의 신생물": [("생식세포종양", SAME), ("생식세포 종양", SAME), ("배아세포종", SAME), ("고환암", RELATED)],
    "편집성 인격장애": [("편집성 성격장애", SAME), ("편집증", RELATED), ("망상장애", RELATED)],
    "사면발이증": [("사면발니", SAME), ("사면발이", SAME), ("이 기생증", BROAD)],
    "피부의 양성 종양": [("피부 양성 종양", SAME), ("지루각화증", RELATED), ("표피낭종", RELATED), ("피지낭종", RELATED)],
    "난소난관염": [("난관염", SAME), ("난소염", SAME), ("골반염", BROAD), ("골반 염증성 질환", BROAD), ("난관 난소 농양", RELATED)],
    "외꺼풀": [("홑꺼풀", SAME), ("쌍꺼풀", RELATED), ("쌍꺼풀 수술", RELATED)],
    "성인 주의력 결핍 과잉행동장애": [("주의력결핍 과잉행동장애", SAME), ("주의력결핍과잉행동장애", SAME), ("ADHD", SAME)],
    "간의 양성 신생물": [("간 양성 종양", SAME), ("간혈관종", RELATED), ("간세포 선종", RELATED), ("국소 결절성 과형성", RELATED),
                  ("간낭종", RELATED)],
    "행동 및 충동 장애": [("충동조절장애", SAME), ("품행장애", SAME), ("적대적 반항장애", SAME), ("간헐적 폭발장애", SAME)],
    "자가면역용혈질환": [("자가면역 용혈성 빈혈", SAME), ("자가면역성 용혈성 빈혈", SAME), ("용혈성 빈혈", BROAD)],
    "척수근육위축": [("척수성 근위축증", SAME), ("척수근위축증", SAME), ("척수성 근육위축", SAME)],
    "삼차 신경병증": [("삼차신경통", SAME), ("삼차신경병증", SAME)],
    "척수구근 근위축증": [("케네디병", SAME), ("척수 연수 근위축증", SAME), ("척수연수근위축", SAME)],
    "연골무형성증": [("연골형성부전", SAME), ("연골 형성 부전증", SAME), ("왜소증", BROAD), ("저신장", RELATED)],
    "윌리암스 증후군": [("윌리엄스 증후군", SAME), ("윌리엄스-뷰렌", SAME)],
    "묘성 증후군": [("고양이 울음 증후군", SAME), ("5p 결실", SAME), ("묘성증후군", SAME)],
    "프라더 윌리 증후군": [("프래더-윌리 증후군", SAME), ("프래더윌리", SAME), ("프라더-윌리", SAME)],
    "비정상적 자궁, 질 출혈": [("비정상 자궁 출혈", SAME), ("이상 자궁 출혈", SAME), ("부정 출혈", SAME), ("부정출혈", SAME),
                      ("기능성 자궁 출혈", SAME), ("질 출혈", SAME)],
}


# 2차(2026-11-09): 이름으로 찾은 근거 문서가 1~4건뿐인 질환 61개. 근거를 더 넓히는 용도
# (병의 대표적인 하위 유형도 '같은 말'로 둔다. 예: 비인두 종양 → 비인두암)
SYNONYMS_FEW = {
    "무지외반증": [("무지외반", SAME), ("엄지발가락 외반", SAME), ("건막류", SAME)],
    "치조골염": [("건성 발치와", SAME), ("건성 치조골염", SAME), ("발치와 치유", RELATED)],
    "아킬레스 건염": [("아킬레스건병증", SAME), ("아킬레스 힘줄염", SAME), ("아킬레스건", BROAD)],
    "임파선염": [("림프절염", SAME), ("림프선염", SAME), ("림프절 비대", RELATED)],
    "수족구병": [("수족구", SAME), ("엔테로바이러스", RELATED), ("콕사키", RELATED)],
    "지체장애": [("지체 장애", SAME), ("신체장애", BROAD), ("운동 장애", RELATED)],
    "만성 치주염": [("풍치", SAME), ("치주염", BROAD), ("치주질환", BROAD), ("치주 질환", BROAD)],
    "헤르페스 바이러스 감염": [("단순포진", SAME), ("단순 헤르페스", SAME), ("헤르페스", SAME), ("HSV", SAME),
                     ("대상포진", RELATED)],
    "만성 비염": [("비염", BROAD), ("알레르기 비염", RELATED), ("혈관운동성 비염", RELATED), ("비후성 비염", RELATED)],
    "바이러스성 장염": [("바이러스성 위장관염", SAME), ("바이러스 장염", SAME), ("로타바이러스", RELATED),
                 ("노로바이러스", RELATED), ("급성 위장관염", BROAD), ("장염", BROAD)],
    "요충증": [("요충", SAME), ("요충 감염", SAME), ("장내 기생충", BROAD)],
    "편도암": [("편도선암", SAME), ("구인두암", BROAD), ("두경부암", BROAD)],
    "일본 뇌염": [("일본뇌염 바이러스", SAME), ("뇌염", BROAD)],
    "틱 장애": [("운동 틱", SAME), ("음성 틱", SAME), ("뚜렛", RELATED), ("투렛 증후군", RELATED)],
    "뎅기열": [("뎅기", SAME), ("뎅기 바이러스", SAME), ("뎅기출혈열", RELATED)],
    "사각턱": [("하악각 비대", SAME), ("교근 비대", SAME), ("하악각", RELATED)],
    "티눈": [("계안", SAME), ("굳은살", RELATED)],
    "고막염": [("수포성 고막염", SAME), ("중이염", RELATED), ("외이도염", RELATED)],
    "태아 알코올 증후군": [("태아 알코올 스펙트럼 장애", SAME), ("FASD", SAME)],
    # 'HAP'(고관절 수술 약어), 'FAS'(FAST 초음파), '지역사회획득'(폐렴 말고 다른 감염에도 씀)은 문맥 검토 후 뺐다,
    "안면 홍조증": [("안면홍조", SAME), ("홍조", BROAD), ("열감", RELATED), ("주사비", RELATED)],
    "새집 증후군": [("빌딩 증후군", SAME), ("실내 공기 오염", RELATED), ("휘발성 유기화합물", RELATED),
               ("화학물질 과민증", RELATED)],
    "인터넷 중독": [("인터넷 게임 장애", SAME), ("게임 중독", SAME), ("스마트폰 중독", RELATED), ("행위 중독", BROAD)],
    "요추 추간판 탈출증": [("허리 디스크", SAME), ("요추 디스크", SAME), ("요추간판", SAME), ("추간판 탈출", BROAD),
                    ("디스크 탈출", BROAD)],
    "광견병": [("공수병", SAME)],
    "광우병": [("변종 크로이츠펠트", SAME), ("vCJD", SAME), ("해면상 뇌병증", SAME), ("크로이츠펠트", BROAD),
            ("프리온", BROAD)],
    "병원 감염성 폐렴": [("병원 획득 폐렴", SAME), ("병원내 폐렴", SAME), ("병원성 폐렴", SAME),
                   ("인공호흡기 관련 폐렴", RELATED)],
    "지역사회성 폐렴": [("지역사회 획득 폐렴", SAME), ("지역사회 폐렴", SAME), ("폐렴", BROAD)],
    "산욕열": [("산욕기 감염", SAME), ("산후 감염", SAME), ("산후열", SAME), ("산욕기 발열", SAME), ("자궁내막염", RELATED)],
    "알코올성 치매": [("알코올 관련 치매", SAME), ("베르니케", RELATED), ("코르사코프", RELATED), ("치매", BROAD)],
    "내반슬": [("O자 다리", SAME), ("오다리", SAME), ("슬내반", SAME), ("내반 슬관절", SAME)],
    "뚜렛 증후군": [("투렛 증후군", SAME), ("뚜렛 장애", SAME), ("투렛", SAME), ("틱 장애", BROAD)],
    "헌팅톤 병": [("헌팅턴병", SAME), ("헌팅턴 무도병", SAME), ("헌팅턴", SAME), ("무도병", BROAD)],
    "신생아 괴사성 장염": [("괴사성 장염", SAME), ("괴사성 소장결장염", SAME), ("괴사성 장결장염", SAME)],
    "대혈관 전위": [("완전 대혈관 전위", SAME), ("대혈관 전위증", SAME), ("선천성 심장병", BROAD), ("선천성 심질환", BROAD)],
    "망상 장애": [("망상", BROAD), ("편집증", RELATED), ("조현병", RELATED)],
    "저신장증": [("저신장", SAME), ("성장호르몬 결핍", RELATED), ("왜소증", RELATED)],
    "폐소공포증": [("폐쇄공포증", SAME), ("특정 공포증", BROAD), ("공포증", BROAD)],
    "신생아 경련": [("신생아 발작", SAME), ("신생아 경기", SAME), ("경련", BROAD)],
    "노인성 난청": [("노년 난청", SAME), ("감각신경성 난청", BROAD), ("난청", BROAD)],
    "해리 장애": [("해리성 장애", SAME), ("해리성 정체성 장애", RELATED), ("해리성 기억상실", RELATED)],
    "제대 탈장": [("배꼽 탈장", SAME), ("탈장", BROAD)],
    "당뇨병성 족부 질환": [("당뇨발", SAME), ("당뇨병성 족부 궤양", SAME), ("당뇨병성 족부궤양", SAME), ("족부 궤양", BROAD)],
    "경추 추간판 탈출증": [("목 디스크", SAME), ("경추 디스크", SAME), ("경추간판", SAME), ("추간판 탈출", BROAD)],
    "콜린성 두드러기": [("운동 유발 두드러기", RELATED), ("두드러기", BROAD)],
    "수부 외상": [("손 외상", SAME), ("손 손상", SAME), ("수지 절단", RELATED), ("손가락 골절", RELATED)],
    "비브리오 패혈증": [("비브리오 불니피쿠스", SAME), ("비브리오", BROAD), ("패혈증", BROAD)],
    "난소의 양성 종양": [("난소 양성 종양", SAME), ("난소 종양", BROAD), ("난소낭종", RELATED), ("기형종", RELATED)],
    "외상성 척수 손상": [("척수 손상", SAME), ("척수 외상", SAME)],
    "골반 염증성 질환": [("골반염", SAME), ("난관염", RELATED)],
    "이상 태위": [("태위 이상", SAME), ("둔위", RELATED), ("횡위", RELATED), ("역아", RELATED)],
    "소화관 내 이물": [("위장관 이물", SAME), ("이물 섭취", SAME), ("이물질 삼킴", SAME), ("식도 이물", RELATED)],
    "급성 류마티스성 열": [("류마티스열", SAME), ("류마티스 열", SAME), ("류마티스성 심장병", RELATED)],
    "열 피로": [("열탈진", SAME), ("일사병", SAME), ("온열질환", BROAD), ("열사병", RELATED)],
    "비인두 종양": [("비인두암", SAME), ("두경부암", BROAD)],
    "당원 축적병": [("글리코겐 축적병", SAME), ("당원병", SAME), ("폼페병", RELATED)],
    "회음 열상": [("회음부 열상", SAME), ("회음 손상", SAME), ("회음절개", RELATED)],
    "만성림프구백혈병": [("만성 림프구성 백혈병", SAME), ("CLL", SAME), ("백혈병", BROAD)],
    "자궁경관무력증": [("자궁경부 무력증", SAME), ("경관무력증", SAME), ("자궁경관 원형 결찰술", RELATED)],
    "근긴장성 이영양증": [("근긴장성 근이영양증", SAME), ("근강직성 이영양증", SAME), ("근긴장증", RELATED),
                   ("근이영양증", BROAD)],
    "출혈성 결막염": [("아폴로 눈병", SAME), ("유행성 결막염", RELATED), ("바이러스 결막염", BROAD), ("결막염", BROAD)],
    "선천성 갑상선기능저하증": [("크레틴병", SAME), ("신생아 갑상선", RELATED), ("갑상선기능저하증", BROAD)],
}


# 짧은 용어 바로 뒤에 붙어도 되는 말(조사 등)
PARTICLES = "이|가|은|는|을|를|에|의|과|와|도|로|으로|및|등|만|까지|이나|나|이라|라|이다|이며|이고"


def squash(s):
    return re.sub(r"\s+", "", s)


def name_aliases(name):
    """질환명 자체로 찾을 말들(1차 분석 eda.py와 같은 방식: 전체, 괄호 밖, 괄호 안)"""
    outside = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)
    inside = re.findall(r"[\(\[](.*?)[\)\]]", name)
    return {v for v in [name, outside, *inside] if len(squash(v)) >= 2}


class DocIndex:
    """국문 근거 문서를 이어 붙여, 어떤 말이 몇 개 문서에 나오는지 빠르게 센다.
    - 4글자 이상: 띄어쓰기를 지운 글에서 찾는다('승모판 역류' = '승모판역류')
    - 3글자 이하: 띄어쓰기를 지우면 '아이 석' → '아이석' 안의 '이석'처럼 단어 경계를 넘어 잘못 걸린다.
      그래서 원래 글에서 단어 시작 자리만 찾고, 뒤에는 조사(이·가·을·에…)나 한글이 아닌 글자만 오게 한다
      ('난소염'이 '난소염전'(난소 꼬임) 안에서 걸리지 않게)
    - 영문 약어(HPV, VRE): 다른 영어 단어 속에 든 경우를 뺀다"""

    def __init__(self, texts):
        self.sq, self.sq_starts = self._join([squash(t) for t in texts])
        self.raw, self.raw_starts = self._join(texts)

    @staticmethod
    def _join(texts):
        parts, starts, pos = [], [], 0
        for t in texts:
            starts.append(pos)
            parts.append(t + "\x00")
            pos += len(t) + 1
        return "".join(parts), starts

    def doc_set(self, term):
        """term이 나오는 문서 번호 집합"""
        t = squash(term)
        if len(t) <= 3 and not t.isascii():
            return self._doc_set_short(t)
        docs, i = set(), self.sq.find(t)
        while i != -1:
            ok = True
            if t.isascii():
                before = self.sq[i - 1] if i > 0 else " "
                after = self.sq[i + len(t)] if i + len(t) < len(self.sq) else " "
                ok = not (before.isascii() and before.isalpha()) and not (after.isascii() and after.isalpha())
            if ok:
                docs.add(bisect.bisect_right(self.sq_starts, i) - 1)
            i = self.sq.find(t, i + 1)
        return docs

    def n_docs(self, term):
        return len(self.doc_set(term))

    def _doc_set_short(self, t):
        # 글자 사이 띄어쓰기는 허용('질 출혈' = '질출혈')
        body = r"\s*".join(map(re.escape, t))
        rx = re.compile(r"(?<![가-힣])" + body + r"(?=[^가-힣]|" + PARTICLES + ")")
        return {bisect.bisect_right(self.raw_starts, m.start()) - 1 for m in rx.finditer(self.raw)}

    def snippet(self, term, width=40):
        """검토용: 그 말이 처음 나오는 곳 앞뒤 글"""
        i = self.raw.find(term)
        return self.raw[max(0, i - width): i + len(term) + width].replace("\n", " ") if i != -1 else ""


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    cov = pd.read_csv(os.path.join(OUT_DIR, "disease_doc_coverage.csv"))
    docs = pd.read_parquet(os.path.join(INTERIM, "medknow_docs.parquet"), columns=["lang", "source_spec", "content"])
    ko = docs[docs.lang == "국문"]
    idx = DocIndex(ko.content.tolist())
    # 국문 문서의 62%가 식약처 의약품 정보(nedrug)다. 이름이 약 설명서의 부작용·금기 목록에만 나오는 경우가 많아서
    # 용어마다 '약 설명서 비율'을 같이 적는다(높으면 그 병을 설명하는 근거로는 약함)
    is_drug = (ko.source_spec == "nedrug").to_numpy()
    del docs, ko
    every = {**SYNONYMS, **SYNONYMS_FEW}

    # 답변 데이터에도 같은 이름이 나오는지(후보의 출처 표시용)
    ans = pd.read_parquet(os.path.join(INTERIM, "healthqa_answers.parquet"),
                          columns=["disease", "intro", "body", "conclusion"])
    ans = ans[ans.disease.isin(every)]
    ans_text = {d: squash((g.intro.fillna("") + g.body.fillna("") + g.conclusion.fillna("")).str.cat())
                for d, g in ans.groupby("disease")}
    del ans

    rows, sets = [], {}
    for disease, cands in every.items():
        group = "근거 0건" if disease in SYNONYMS else "근거 1~4건"
        for term, rel in cands:
            ds = idx.doc_set(term)
            sets[(disease, term)] = ds
            drug = round(float(is_drug[list(ds)].mean()), 2) if ds else None
            rows.append({"질환명": disease, "대상": group, "의학 용어": term, "관계": rel, "국문 문서 수": len(ds),
                         "약 설명서 비율": drug,
                         "답변에도 나옴": squash(term) in ans_text.get(disease, "")})
    syn = pd.DataFrame(rows)
    kept = syn[syn["국문 문서 수"] > 0]
    kept.to_csv(os.path.join(OUT_DIR, "disease_synonyms.csv"), index=False, encoding="utf-8-sig")

    # ---------------- 효과 1: 근거 0건 질환 → 근거 문서가 1건 이상인 질환·질문 비율
    has = {d: n > 0 for d, n in zip(cov.disease, cov.n_docs)}

    def covered(rels):
        ok = dict(has)
        for d in kept[kept["관계"].isin(rels)]["질환명"]:
            ok[d] = True
        n_dis = sum(ok.values())
        n_q = cov[cov.disease.map(ok)].n.sum()
        return {"diseases": int(n_dis), "disease_rate": round(n_dis / len(cov), 4),
                "question_rate": round(float(n_q / cov.n.sum()), 4)}

    no_doc = set(SYNONYMS)
    still = sorted(no_doc - set(kept[kept["관계"] == SAME]["질환명"]))
    still_any = sorted(no_doc - set(kept[kept["관계"].isin([SAME, BROAD])]["질환명"]))

    # ---------------- 효과 2: 근거 1~4건 질환 → 이름 + 같은 말로 찾은 문서 수(겹치는 문서는 한 번만)
    few_rows = []
    for d, cands in SYNONYMS_FEW.items():
        base = set().union(*[idx.doc_set(a) for a in name_aliases(d)])
        same = set().union(base, *[sets[(d, t)] for t, r in cands if r == SAME])
        broad = set().union(same, *[sets[(d, t)] for t, r in cands if r == BROAD])
        few_rows.append({"disease": d, "before": len(base), "same": len(same), "same_broad": len(broad)})
    few = pd.DataFrame(few_rows)
    few.to_csv(os.path.join(INTERIM, "few_doc_effect.csv"), index=False, encoding="utf-8-sig")  # 검토용

    stats = {
        "n_candidates": len(syn), "n_kept": len(kept),
        "n_dropped_zero_docs": int((syn["국문 문서 수"] == 0).sum()),
        "kept_by_relation": kept["관계"].value_counts().to_dict(),
        "zero_doc_group": {
            "n_diseases": len(no_doc),
            "before": covered([]),
            "after_same": covered([SAME]),
            "after_same_broad": covered([SAME, BROAD]),
            "still_no_doc_same": still,
            "still_no_doc_same_broad": still_any,
        },
        "few_doc_group": {
            "n_diseases": len(few),
            "median_docs": {"before": float(few.before.median()), "same": float(few.same.median()),
                            "same_broad": float(few.same_broad.median())},
            "diseases_5plus_docs": {"before": int((few.before >= 5).sum()), "same": int((few.same >= 5).sum()),
                                    "same_broad": int((few.same_broad >= 5).sum())},
            "no_gain_same": sorted(few[few.same == few.before].disease),
        },
    }
    with open(os.path.join(OUT_DIR, "stats_synonyms.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
