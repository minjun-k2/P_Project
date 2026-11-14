"""119 신고 전사문에서 지명(위치를 알려 주는 말)을 지운다.

왜 하나: 119 신고 원문은 [개인정보]로 일부만 가려져 있고 동 이름·도로명·아파트 이름이 그대로 남아 있다.
M1 응급도 학습에는 '어디인지'가 필요 없고, 남겨 두면 개인정보 위험만 생긴다.

어떻게 하나 (규칙 기반, 단어 하나씩 검사):
  1. 가림 표시 정리   : [개인정보]·[확인불가]·*** 표시를 지운다
  2. 숫자 주소        : 101동, 1203호, 36길, 9단지, 전화번호처럼 숫자가 들어간 주소
  3. 행정구역         : 서울시·관악구 같은 시·구 목록, '○○동'(출동·운동 같은 일반 단어는 제외)
  4. 도로명           : 데이터에서 '뒤에 번지 번호가 자주 오는 ○○로·○○길'을 도로명으로 본다
  5. 건물·시설 이름   : ○○아파트, ○○빌라, ○○역, ○○초등학교, ○○은행처럼 끝말로 찾는다
                       '현대 아파트'처럼 띄어 쓴 경우 앞 단어도 지운다
  6. 위치만 말한 줄   : 지우고 나서 '예, [지명] 앞이요'처럼 지명 말고 남는 내용이 없는 줄은 통째로 뺀다
지운 자리는 [지명]으로, 전화번호는 [전화]로 바꾼다(설계서 F-04와 같은 표시). 증상을 말한 문장은 지명만 바뀌고 그대로 남는다.
2026-11-09 팀장 결정: 표시를 [지명] 하나로 통일하고 시도·시군구 이름도 가린다. 기준선에서 모델이 '첨단'(광주 첨단지구)·
'전대'(전남대병원) 같은 동네·병원 줄임말을 지역 신호로 배워서, 이런 말(LANDMARKS)도 추가했다.

한계: 끝말이 없는 가게·회사 이름(예: '○○상사 뒤쪽')은 잡지 못한다. 결과 검토 방법은
ai/collector/지명제거_설명.md 참고.

실행: python ai/collector/remove_places.py
입력: data/interim/call119.parquet  →  출력: data/interim/call119_clean.parquet
검토용 파일(원문 포함, 커밋 금지): data/interim/review_places/
"""
import json
import os
import re
from collections import Counter

import pandas as pd

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json
IN = os.path.join(DATA_DIR, "interim", "call119.parquet")
OUT = os.path.join(DATA_DIR, "interim", "call119_clean.parquet")
REVIEW = os.path.join(DATA_DIR, "interim", "review_places")
STATS = os.path.join(STATS_DIR, "stats_places.json")

MARK = "[지명]"
PHONE = "[전화]"

# ---------------------------------------------------------------- 목록(사전)
# 시·도와 주변 도시 (신고 지역이 서울·인천·광주뿐이라 그 주변만 넣음)
# '경기'(경기를 일으키다)·'일산'(일산화탄소)은 증상·사고 단어와 겹쳐서 '경기도'만 넣고 일산은 뺌
CITIES = """서울 서울시 서울특별시 인천 인천시 인천광역시 광주 광주시 광주광역시 경기도
부천 부천시 김포 김포시 고양시 성남시 분당 안양 안양시 광명 광명시 시흥 시흥시
송도 청라 영종 하남 하남시 의정부 남양주 수원 용인 파주 과천 강화군 강화읍 옹진군 영종도 나주 담양 화순 장성""".split()

# 서울 25개 구, 인천·광주 자치구, 주변 도시의 구
GU = """종로구 중구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구 서대문구
마포구 양천구 강서구 구로구 금천구 영등포구 동작구 관악구 서초구 강남구 송파구 강동구
동구 미추홀구 연수구 남동구 부평구 계양구 서구 남구 북구 광산구
덕양구 일산동구 일산서구 분당구 수정구 중원구 원미구 소사구 오정구 만안구 동안구""".split()

# 아파트 브랜드 (끝에 '아파트'를 안 붙이고 말하는 경우가 많음)
BRANDS = """래미안 힐스테이트 푸르지오 아이파크 더샵 센트레빌 롯데캐슬 e편한세상 이편한세상 주공 휴먼시아
꿈에그린 데시앙 두산위브 리첸시아 자이 SK뷰 한라비발디 우방 부영 호반
현대 대림 우성 한신 극동 벽산 동아 신동아 두산 삼익 한양 금호 쌍용 대우 한라 동부 효성 경남 미성 삼성 롯데""".split()

# 위치를 알려 줄 때 자주 쓰는 가게·상가 이름 (편의점·카페·마트 체인)
STORES = """씨유 CU GS25 세븐일레븐 이마트24 이마트 홈플러스 롯데마트 롯데몰 스타벅스 파리바게뜨 롯데리아 맥도날드
다이소 올리브영 파파존스 투썸플레이스 이디야 뚜레쥬르 코스트코 하나로마트 파리바게트 에스오일 GS칼텍스 포스코""".split()

# 동네·대학·병원 줄임말 (지역을 알려 주는 말). 글만 보고 지역을 맞히는 모델로 찾은 것(지명제거_설명.md 7절)
LANDMARKS = """첨단 전대 전남대 조대 조선대 상무 무등 수완 중흥 모아엘가 남광주 광천 충장 송정 풍암 운암 금호지구
연수 검단 인하 인하대 작전 소래 하늘도시 영종 청라 주안 구월 간석 만수 계산 풍림 인천성모 길병원""".split()

# 시·도 이름으로 시작하는 말은 뒤에 무엇이 붙어도 통째로 지운다(인천공항, 광주역, 서울대병원)
CITY_PREFIX = ("서울", "인천", "광주", "부천", "김포", "안양", "광명", "의정부", "남양주")  # 고양(고양이)·성남은 뺌

# 구 이름에서 '구'를 뺀 형태('관악', '은평'). '동안·수정·연수·동작'처럼 일반 단어와 겹치는 것은 뺀다
GU_STEM_NOT = set("수정 동안 연수 동작 소사 중원 오정 만안 원미 덕양 일산동 일산서".split())

# '○○동'에서 '동'을 뺀 말이 일반 단어인 경우 (방학동 ↔ 방학, 가정동 ↔ 가정)
DONG_STEM_NOT = set("""방학 대학 가정 수색 신용 대조 중앙 사직 무학 산수 신생 일신 효자 행운 공항 신사 보건 학원 시장
연산 장수 신천 도원 성남 대화 원동 노동 상동 중동 이동 서동 남동 북동 장동 창동 학동 본동 신동 대동 금동 은동
장기 용종 화학 인사 자문 운수 장사 창사 인문 전능 천연 하산 이장 폭포 하양 하야 창호 정산 인수 원정 용암 작전 대지
무기 도덕 신원 선악 동양 광장 수의 승인 구이 내수 남북 연수 성매 이바 지야 초의 재출 인의 의암 창의 지평 주성""".split())

# 끝말이 '리'인 지명은 머리·다리·허리와 헷갈려서 목록으로만 잡는다
RI_PLACES = "답십리 청량리 왕십리 미아리 수유리 길음리 황천리".split()

# '○○동'이지만 지명이 아닌 단어 (단어 전체가 같을 때만 제외. '백운동'은 지명이라 '운동'으로 끝나도 지움)
DONG_NOT_PLACE = """출동 이동 거동 공동 운동 자동 작동 활동 시동 행동 난동 냉동 진동 충동 병동 아동 유동 연동
동동 구동 부동 고동 감동 노동 변동 소동 발동 기동 수동 합동 몇동 무슨동 앞동 뒷동 옆동 가동 나동 다동
경동 전동 흔동 혼동 파동 미동 반동 율동 격동 선동 경거망동 오작동""".split()
# 이 말로 끝나면 지명이 아님: 구급출동, 심장박동, 심방세동, 격리병동, 자살충동 (의료 단어가 지워지면 안 됨)
DONG_SUFFIX_NOT = ("출동", "박동", "세동", "병동", "충동", "활동", "행동", "작동", "진동", "냉동", "자동", "감동", "난동", "이동")

# 건물·시설을 나타내는 끝말. 이 끝말로 끝나는 단어는 지명으로 본다
FACILITY = """아파트 빌라 빌리지 맨션 오피스텔 타운 하이츠 캐슬 팰리스 타워 빌딩 프라자 플라자 상가 시장 마트
백화점 터미널 정류장 공원 초등학교 중학교 고등학교 대학교 초교 여고 여중 학교 병원 의원 요양원 교회 성당
은행 매장 공장 호텔 모텔 마을 박물관 미술관 도서관 체육관 경기장 사거리 삼거리 오거리 네거리 교차로 휴게소 주차장 파출소 지구대 우체국
주민센터 복지센터 구청 시청 군청 단지 지구 고시원 편의점 약국 빌 역
카페 미용실 목장 축구장 운동장 하차장 승강장 식당 학원 어린이집 유치원 경로당 회관 노래방 찜질방 사우나 피시방 점
하우스 상사 주유소 쇼핑몰 포차 꽃집 플라워""".split()

# 띄어 쓴 이름 뒤에 오는 시설 단어 ('현대 아파트', '아우디 매장')
BARE_FACILITY = tuple("""아파트 빌라 빌리지 맨션 오피스텔 타운 하이츠 캐슬 빌딩 프라자 플라자 상가 마트 매장 공장 호텔 모텔
교회 성당 은행 카페 미용실 마을 사거리 삼거리 오거리 네거리 시장 타워 고시원 편의점 터미널 공원 박물관
하우스 상사 주유소 쇼핑몰 요양원 꽃집""".split())

# '○○점'(지점 이름)이지만 지명이 아닌 말: 붉은 반점, 문제점 등
DOT_NOT = ("반점", "문제점", "차이점", "공통점", "출발점", "꼭짓점", "교차점", "시작점", "이상점", "시점", "관점", "단점",
           "장점", "정점", "초점", "이점", "상점", "결점", "중점", "요점", "허점", "오점", "만점", "접점", "점점", "흑점")
FACILITY.sort(key=len, reverse=True)  # 긴 끝말부터 검사(예: '초등학교'를 '학교'보다 먼저)

# 끝말은 맞지만 지명이 아닌 단어
FACILITY_NOT_PLACE = set("""지역 구역 방역 면역 기역 통역 무역 광역 권역 미역 전역 내역 다음역 흡연구역 이역
전단지 장단지 그래가지구 이지구 지하철역 전철역 기차역 대학병원 요양병원 종합병원 동네병원 동물병원 개인병원
정신병원 아동병원 한방병원 초등학교 중학교 고등학교 대학교 지하주차장 공영주차장 버스정류장 한의원 새마을 우리마을
시골마을 어린이공원 놀이터공원 축구장 운동장 구내식당 학교식당 큰병원 그병원 이병원 저병원 근처병원 국회의원 치과의원 동네약국 근처약국
우리병원 무슨병원 어느병원 무슨아파트 어느아파트 무슨역 어느역 무슨학교 어느학교 우리학교 그학교""".split())

# 띄어 쓴 시설 이름('현대 아파트')에서 앞 단어를 지우지 않을 때 (앞 단어가 이런 말이면 지명이 아님)
PREV_NOT_NAME = set("""버스 마을버스 시내버스 지하 있는 사는 어린이 아파트 빌라 상가 장기 노인 셀프 무인 그 이 저 그런 이런 저런 우리 저희 제 내 여기 저기 거기 앞 뒤 옆 근처 동네 큰 작은 무슨 어느 어떤
다른 같은 그냥 지금 예 네 아 어 좀 바로 집 저희집 우리집 대학 종합 요양 개인 동물 가까운 다니는 다니던 아는
응급 근처에 옆에 앞에 뒤에 건너편 맞은편 그쪽 이쪽 저쪽 한 두 세 큰길 이제 막 쪽 그게 저게 이게 여기가 거기가""".split())

# 도로명 판정에서 빼는 일반 단어 (뒤에 숫자가 자주 와도 지명이 아님)
ROAD_NOT_PLACE = set("길 로 서로 직선거리로 바로 대로 키로 거리로 번호로 주소로 미래로".split())

# 위치만 말한 줄을 가릴 때, 지명 말고 이런 말만 남으면 '내용 없음'으로 본다
FILLER = set("""예 네 아 어 응 음 그 저 이 여기 저기 거기 여기가 거기가 여기는 여기요 저기요 거기요 바로 그냥 좀 지금
앞 뒤 옆 쪽 근처 건너편 맞은편 앞에 뒤에 옆에 쪽에 근처에 앞이요 앞에요 뒤쪽 옆쪽 이요 에요 예요 이에요 입니다
이고 인데 인데요 이거든요 거든요 맞아요 맞습니다 요 에 에서 있어요 있는 있는데 사는 살아요 집 집이요 주소 주소가
주소는 주소요 위치 위치가 위치는 네네 예예 네네네 예예예 아니 아니요 그러니까 뭐지 저기가 어디 어디냐면 거
제가 저희 저희가 우리 동 호 번지 몇 몇동 몇호 층 차 단지 가 나 다 라 쪽으로 으로 쪽이요 쪽이에요 근처요 근처예요
이라고 라고 이고요 거기서 여기서 맞죠 맞나요 정문 후문 입구 출구 방향 방향으로 주소는요 사거리 앞쪽 뒤쪽에 앞쪽에
건너편에 맞은편에 바로앞 정문에 후문에 입구에 쪽에요 쪽인데 앞인데 이에요요 이구요 구요 예요요 동이요 호요
여기예요 저기예요 거기예요 이요요 아파트 빌라 시 구 길 로""".split())


# 지명 바로 뒤에 붙어도 되는 말(조사·위치 표현). 이게 아니면 지명이 아니라 다른 단어의 일부로 본다
ATTACHED = re.compile(r"^(?:$|\d|이|가|은|는|을|를|에|의|도|만|로|으로|요|예|입|인|임|라|까지|부터|하고|랑|쪽|앞|뒤|옆"
                      r"|근처|안|밖|건너|맞은|정문|후문|입구|출구|사거리|삼거리|오거리|네거리|점|지점|본점|상가|번|쯤|께"
                      r"|부근|방향|방면|거든|였|이었|고|나|야|사거리|주민|아파트|빌라|단지|동|호|길|구|역|시|쪽)")


def build_dong_stems(texts):
    """'상계동'에서 '상계'처럼, 동 이름에서 '동'을 뺀 말도 지명으로 쓰인다('상계주공', '서창 ○○아파트').
    데이터에 '○○동'으로 20번 이상 나온 이름 중, '○○'만 따로 쓰인 횟수가 '○○동'의 3배를 넘지 않는 것만 쓴다
    (3배를 넘으면 '방학'·'가정'처럼 일반 단어로 더 많이 쓰인다는 뜻)."""
    words = Counter()
    for t in texts:
        words.update(re.findall(r"[가-힣]+", t))
    dong = Counter()
    for w, n in words.items():
        if len(w) >= 3 and w.endswith("동") and w not in DONG_NOT_PLACE and not w.endswith(DONG_SUFFIX_NOT):
            dong[w[:-1]] += n
    stems = set()
    for stem, n in dong.items():
        if n >= 20 and len(stem) >= 2 and stem not in DONG_STEM_NOT and words[stem] <= 3 * n:
            stems.add(stem)
    return stems


def build_road_names(texts):
    """도로명 사전을 데이터에서 만든다.
    '○○로'·'○○길' 단어 중 바로 뒤에 숫자나 [개인정보](번지를 가린 것)가 오는 비율이 30% 이상이면 도로명으로 본다.
    예: '동일로 [개인정보]', '자하문로 36길' → 도로명 / '바로 와 주세요', '병원으로' → 도로명 아님"""
    total, followed = Counter(), Counter()
    for t in texts:
        toks = re.findall(r"\[개인정보\]|[가-힣A-Za-z0-9]+", t)
        for a, b in zip(toks, toks[1:]):
            if re.search(r"(로|길)$", a) and not a.endswith("으로") and not a[0].isdigit():
                total[a] += 1
                if b == "[개인정보]" or b[0].isdigit() or b.startswith("번길"):
                    followed[a] += 1
    roads = {w for w, n in total.items()
             if n >= 5 and followed[w] / n >= 0.3 and w not in ROAD_NOT_PLACE and len(w) >= 2}
    return roads


class PlaceRemover:
    def __init__(self, roads, dong_stems=frozenset()):
        # 이름 목록(시·구·도로·브랜드·리)은 한 사전으로 모은다. 긴 이름부터 비교한다
        gu_stems = {g[:-1] for g in GU if len(g) >= 3} - GU_STEM_NOT
        self.name_set = (set(CITIES) | set(GU) | set(BRANDS) | set(STORES) | set(RI_PLACES) | set(LANDMARKS)
                         | roads | gu_stems | dong_stems)
        # 119·112는 전화번호라 제외. '2가지'·'2호선'처럼 뒤에 다른 말이 붙으면 아래 ATTACHED 검사에서 걸러진다
        self.re_number_addr = re.compile(r"^(?!11[29](?!\d))\d+(번길|호선|동|호|번지|단지|블록|길|로|가|지구|라인)")
        self.re_exit = re.compile(r"\d+\s*번\s*(?:출구|게이트|승강장)")                # 3번 출구 (지하철역 위치)
        self.re_hangul_road = re.compile(r"^[가-힣]{1,8}(?:\d*[가나다라마바사]?길|\d+로)")  # 승방길·36길·가길·이음6로
        self.re_dong = re.compile(r"^[가-힣]{1,5}?\d*동")                        # 신림동, 목4동, 창2동
        self.re_eup = re.compile(r"^[가-힣]{2,4}읍")
        self.re_phone = re.compile(r"\d{2,4}[- ]?\d{3,4}[- ]\d{4}|\d{9,}")
        self.re_id = re.compile(r"(?<!\d)\d{2,}-\d{2,}(?!\d)")                   # 101-1203, 07-267 같은 번호
        self.masked = Counter()   # 무엇을 지웠는지 기록(검토용)

    # ------------------------------------------------------------ 단어 하나 검사
    def place_prefix(self, w):
        """단어 w의 앞부분이 지명이면 그 길이를 돌려준다(뒤에 붙은 조사 '에·이요' 등은 남김). 아니면 0.
        지명 뒤에 붙은 말이 조사·위치 표현이 아니면(예: '경동'+'맥', '스'+'마트'+'폰') 지명으로 보지 않는다."""
        if w.startswith(CITY_PREFIX):                        # 3) 시·도 이름으로 시작하는 말은 통째로
            return len(w)
        m = self.re_number_addr.match(w)                     # 2) 숫자 주소
        if m and (ATTACHED.match(w[m.end():]) or self._extend(w[m.end():])):
            return m.end() + self._extend(w[m.end():])
        for L in range(min(len(w), 15), 1, -1):              # 3)·4) 시·구·도로명·브랜드 목록 (긴 이름부터)
            if w[:L] in self.name_set:
                ext = self._extend(w[L:])
                if ext or ATTACHED.match(w[L:]):
                    # '연수동', '상계역'처럼 바로 뒤에 지명 끝말 한 글자가 붙으면 그것까지 지운다
                    tail = 1 if not ext and w[L:L + 1] and w[L] in "동구시군읍면리역로길" else 0
                    return L + ext + tail
        m = self.re_dong.match(w)                            # 3) ○○동
        if m and m.group() not in DONG_NOT_PLACE and not m.group().endswith(DONG_SUFFIX_NOT):
            ext = self._extend(w[m.end():])
            if ext or ATTACHED.match(w[m.end():]):
                return m.end() + ext
        m = self.re_eup.match(w)
        if m and ATTACHED.match(w[m.end():]):
            return m.end()
        n = self._facility_end(w)                            # 5) 시설 이름
        if n:
            return n
        m = self.re_hangul_road.match(w)                     # 4) 번호 붙은 길 이름
        if m and not w.startswith(("골목", "큰", "뒷", "옆", "샛", "산책", "둘레", "갓", "찻", "철", "사잇")):
            if w[:m.end()] not in ("길", "옮길", "생길", "가시길", "불길") and ATTACHED.match(w[m.end():]):
                return m.end()
        return 0

    def _facility_end(self, w):
        """'○○아파트에요' → '○○아파트'까지의 길이. 끝말 앞에 이름(1글자 이상, 역·빌은 2글자 이상)이 있어야 한다."""
        for suf in FACILITY:
            i = w.find(suf)
            while i != -1:
                need = 2 if suf in ("역", "빌", "점") else 1
                end = i + len(suf)
                if suf == "점" and w[:end].endswith(DOT_NOT):
                    i = w.find(suf, i + 1)
                    continue
                if i >= need and w[:end] not in FACILITY_NOT_PLACE and ATTACHED.match(w[end:]):
                    return end + self._extend(w[end:])
                i = w.find(suf, i + 1)
        return 0

    def _extend(self, rest):
        """'관악구신림동', '서울역'처럼 붙여 쓴 지명·시설 끝말이 이어지면 거기까지 같이 지운다."""
        if not rest:
            return 0
        for suf in FACILITY:
            if rest.startswith(suf) and ATTACHED.match(rest[len(suf):]):
                return len(suf)
        return self.place_prefix(rest)

    # ------------------------------------------------------------ 한 줄 처리
    def clean_line(self, line):
        line = re.sub(r"\**\[(개인정보|확인불가)\]", " ", line)       # 1) 가림 표시 정리
        line = self.re_phone.sub(PHONE, line)
        line = self.re_id.sub(MARK, line)
        line = self.re_exit.sub(MARK, line)
        parts = re.split(r"([가-힣A-Za-z0-9]+)", line)              # 단어와 단어 사이(공백·문장부호)를 번갈아 담음
        words_idx = [i for i in range(1, len(parts), 2)]
        for k, i in enumerate(words_idx):
            w = parts[i]
            n = self.place_prefix(w)
            if n:
                self.masked[w[:n]] += 1
                parts[i] = MARK + w[n:]
                continue
            # 5) 띄어 쓴 시설 이름: '현대 아파트' → 앞 단어도 지명
            if k > 0 and self._is_bare_facility(w):
                j = words_idx[k - 1]
                prev = parts[j]
                if len(prev) >= 2 and not prev.startswith(MARK) and prev not in PREV_NOT_NAME \
                        and parts[j + 1].strip() == "" and not prev.isdigit():
                    self.masked[prev] += 1
                    parts[j] = MARK
        out = "".join(parts)
        out = re.sub(r"(\[지명\]\s*)+\[지명\]", MARK, out)            # [지명] [지명] → [지명]
        return re.sub(r"\s+", " ", out).strip()

    @staticmethod
    def _is_bare_facility(w):
        """'현대 아파트'의 '아파트'처럼, 앞에 이름이 띄어 쓰여 오는 시설 단어인지.
        '점'(점점), '병원'(큰 병원), '요양원'(장기 요양원)처럼 앞에 일반 단어가 오기 쉬운 말은 넣지 않는다."""
        return w.startswith(BARE_FACILITY)

    @staticmethod
    def has_content(line):
        """[지명]·[전화]와 맞장구·위치 표현을 빼고도 남는 말이 있으면 True"""
        rest = line.replace(MARK, " ").replace(PHONE, " ")
        words = re.findall(r"[가-힣A-Za-z]+", rest)
        return any(w not in FILLER for w in words)

    def clean_text(self, text):
        """신고 1건 → (정리된 글, 지운 지명 수, 뺀 줄 수)"""
        if not isinstance(text, str):
            return "", 0, 0
        before = sum(self.masked.values())
        kept, dropped = [], 0
        for raw in text.split("\n"):
            line = self.clean_line(raw)
            if not line:
                continue
            if (MARK in line or PHONE in line) and not self.has_content(line):   # 6) 위치·번호만 말한 줄
                dropped += 1
                continue
            kept.append(line)                                 # '예.', '네네' 같은 맞장구 줄은 그대로 둔다
        return "\n".join(kept), sum(self.masked.values()) - before, dropped


# ---------------------------------------------------------------- 검증용
# 증상·응급 단어가 지우기 전후로 그대로 남았는지 확인할 목록
# '아파'는 '아파트', '배'는 '방배동'과 겹치므로 겹치지 않는 형태로 센다
SYMPTOM_WORDS = """숨 호흡 가슴 흉통 의식 마비 경련 발작 피가 피를 출혈 구토 토했 토하 열이 고열 머리 두통 배가 배를 복통
다리 허리 팔이 팔을 어지 쓰러 아파요 아파서 아프 통증 심장 맥박 혈압 당뇨 기절 쉬어 쉬지 저려 저림 화상 골절 넘어 다쳐
다치 기침 설사 임신 진통""".split()

# 1차 분석(eda.py)에서 '지명 단어'를 셀 때 쓴 정규식. 지우기 전후 비교용
EDA_PLACE_RE = r"[가-힣]+(?:동|아파트|빌라|빌|오피스텔|마을|리)\b"
# 위 정규식은 '빨리·우리·머리'까지 세서 지명 비율을 부풀린다. '리'를 뺀 것도 같이 본다
EDA_PLACE_RE_NO_RI = r"[가-힣]+(?:동|아파트|빌라|빌|오피스텔|마을)\b"


def count_symptoms(texts):
    c = Counter()
    for t in texts:
        for w in SYMPTOM_WORDS:
            c[w] += t.count(w)
    return c


def main():
    df = pd.read_parquet(IN)
    print(f"신고 {len(df):,}건 읽음")

    all_text = pd.concat([df.caller_text, df.taker_text]).fillna("")
    roads = build_road_names(all_text)
    dong_stems = build_dong_stems(all_text)
    print(f"도로명 사전 {len(roads):,}개, 동 이름 줄임말 {len(dong_stems):,}개 (데이터에서 자동 추출)")
    pr = PlaceRemover(roads, dong_stems)

    res = df.caller_text.map(pr.clean_text)
    df["caller_clean"] = res.map(lambda r: r[0])
    df["caller_n_masked"] = res.map(lambda r: r[1])
    df["caller_n_dropped_lines"] = res.map(lambda r: r[2])
    caller_masked = Counter(pr.masked)
    df["taker_clean"] = df.taker_text.map(lambda t: pr.clean_text(t)[0])

    df.drop(columns=["caller_text", "taker_text"]).to_parquet(OUT, index=False)
    print(f"저장: {OUT}")

    # ---------------- 전후 비교 수치 (원문 없이 숫자만 → docs에 저장)
    ems = df[df.disaster_large == "구급"]
    raw, clean = ems.caller_text.fillna(""), ems.caller_clean
    sym_before, sym_after = count_symptoms(raw), count_symptoms(clean)
    stats = {
        "n_calls": len(df), "n_ems": len(ems), "n_road_names": len(roads), "n_dong_stems": len(dong_stems),
        "eda_place_regex_rate": {"before": round(float(raw.str.contains(EDA_PLACE_RE).mean()), 4),
                                 "after": round(float(clean.str.contains(EDA_PLACE_RE).mean()), 4)},
        "eda_place_regex_no_ri_rate": {"before": round(float(raw.str.contains(EDA_PLACE_RE_NO_RI).mean()), 4),
                                       "after": round(float(clean.str.contains(EDA_PLACE_RE_NO_RI).mean()), 4)},
        "mask_tag_rate_before": round(float(raw.str.contains(r"\[개인정보\]").mean()), 4),
        "calls_with_masked_place": round(float((ems.caller_n_masked > 0).mean()), 4),
        "masked_per_call": {"mean": round(float(ems.caller_n_masked.mean()), 2),
                            "median": float(ems.caller_n_masked.median())},
        "dropped_lines_per_call": round(float(ems.caller_n_dropped_lines.mean()), 2),
        "chars": {"before": int(raw.str.len().sum()), "after": int(clean.str.len().sum())},
        "symptom_words_kept": round(sum(sym_after.values()) / max(1, sum(sym_before.values())), 4),
        "symptom_words_lowest_kept": sorted(
            [(w, round(sym_after[w] / sym_before[w], 3)) for w in SYMPTOM_WORDS if sym_before[w] >= 100],
            key=lambda x: x[1])[:8],
        "empty_after_clean": int((clean.str.len() == 0).sum()),
    }
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    # ---------------- 사람이 눈으로 확인할 파일 (원문 포함 → data/interim 안에만, 커밋 금지)
    os.makedirs(REVIEW, exist_ok=True)
    pd.DataFrame(caller_masked.most_common(), columns=["지운 말", "횟수"]).to_csv(
        os.path.join(REVIEW, "masked_words.csv"), index=False, encoding="utf-8-sig")
    sample = ems.sample(50, random_state=7)
    with open(os.path.join(REVIEW, "sample_before_after.txt"), "w", encoding="utf-8") as f:
        for _, r in sample.iterrows():
            f.write(f"===== {r.record_id} | 중증도 {r.triage} | 지운 지명 {r.caller_n_masked}개, 뺀 줄 {r.caller_n_dropped_lines}개\n")
            f.write("[전]\n" + (r.caller_text or "") + "\n[후]\n" + r.caller_clean + "\n\n")
    print(f"검토 파일: {REVIEW}/")


if __name__ == "__main__":
    main()
