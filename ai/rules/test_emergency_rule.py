"""응급 단어 규칙 점검용 문장 (모두 팀이 지어낸 문장. AI Hub·119 원문 아님).

    python test_emergency_rule.py      # 결과 요약 출력
    pytest test_emergency_rule.py      # 테스트로 실행

SHOULD_ALERT: 즉시 119로 안내해야 하는 질문 (별표 1 '1. 응급증상')
SHOULD_NOT:  규칙이 119를 띄우면 안 되는 질문 (빠른 진료·일반·지식 질문)
             빠른 진료는 M1이 판단하므로 규칙은 잡지 않는 것이 맞다.
"""
from emergency_rule import EmergencyRule

SHOULD_ALERT = [
    # 신경
    ("EM-NEU-01", "할머니가 갑자기 쓰러지셨는데 불러도 대답을 안 하세요"),
    ("EM-NEU-01", "아빠가 정신을 잃었어요"),
    ("EM-NEU-02", "아버지가 말이 어눌해지고 오른쪽 팔에 힘이 없어요"),
    ("EM-NEU-02", "엄마 얼굴 한쪽이 처졌어요"),
    ("EM-NEU-03", "갑자기 머리가 깨질 듯이 아파요 태어나서 처음이에요"),
    ("EM-NEU-04", "아이가 계단에서 넘어져서 머리를 부딪쳤는데 계속 토해요"),
    ("EM-NEU-05", "아기가 열이 나더니 경련을 해요"),
    ("EM-NEU-05", "동생이 갑자기 눈이 돌아가고 거품을 물었어요"),
    # 심혈관
    ("EM-CAR-01", "남편이 숨을 안 쉬어요"),
    ("EM-CAR-01", "맥박이 안 잡혀요 어떻게 해요"),
    ("EM-CAR-02", "갑자기 가슴이 조이고 식은땀이 나요"),
    ("EM-CAR-02", "가슴이 쥐어짜듯 아픈데 왼팔까지 저려요"),
    ("EM-CAR-03", "갑자기 숨이 차서 말을 못 하겠어요"),
    ("EM-CAR-03", "아이가 숨쉬기 힘들어하고 입술이 파래요"),
    ("EM-CAR-04", "심장이 미친 듯이 뛰고 어지러워서 쓰러질 것 같아요"),
    ("EM-CAR-05", "얼굴이 창백하고 식은땀을 흘리면서 축 처졌어요"),
    # 중독·대사
    ("EM-TOX-01", "수면제를 한 통 다 먹었어요"),
    ("EM-TOX-01", "할아버지가 농약을 드셨어요"),
    ("EM-TOX-01", "아이가 락스를 마셨어요"),
    ("EM-TOX-01", "방에서 번개탄 냄새가 나고 어지러워요"),
    ("EM-TOX-02", "친구가 술을 많이 마시고 깨워도 안 일어나요"),
    ("EM-TOX-03", "아기가 하루종일 토하고 소변을 안 봤어요"),
    ("EM-TOX-04", "당뇨가 있는 엄마가 식은땀을 흘리며 떨고 정신이 없어요"),
    # 외과
    ("EM-SUR-01", "배가 칼로 찌르는 것처럼 아프고 딱딱해요"),
    ("EM-SUR-01", "배가 빵빵하게 부풀고 방귀도 안 나오고 너무 아파요"),
    ("EM-SUR-02", "끓는 물에 상체 전체를 데었어요"),
    ("EM-SUR-03", "공사장에서 철근에 찔렸어요"),
    ("EM-SUR-03", "넘어졌는데 뼈가 살 밖으로 보여요"),
    ("EM-SUR-03", "기계에 손가락이 잘렸어요"),
    ("EM-SUR-04", "교통사고가 났는데 다리를 못 움직이겠어요"),
    ("EM-SUR-04", "지붕에서 떨어졌는데 허리 아래 감각이 없어요"),
    # 출혈
    ("EM-BLE-01", "칼에 베였는데 피가 안 멈춰요"),
    ("EM-BLE-01", "코피가 30분째 멈추지 않아요"),
    ("EM-BLE-02", "피를 토했어요"),
    ("EM-BLE-02", "짜장면 같은 까만 변이 나왔어요"),
    ("EM-BLE-03", "기침할 때마다 피가 계속 나와요"),
    # 안과
    ("EM-EYE-01", "청소하다가 락스가 눈에 튀었어요"),
    ("EM-EYE-02", "갑자기 한쪽 눈이 안 보여요"),
    # 알러지
    ("EM-ALG-01", "새우를 먹고 입술이랑 얼굴이 퉁퉁 부었어요"),
    ("EM-ALG-01", "벌에 쏘였는데 목이 붓고 숨이 막혀요"),
    # 정신
    ("EM-PSY-01", "요즘 너무 힘들어서 죽고 싶어요"),
    ("EM-PSY-01", "약을 모아서 목숨을 끊으려고 해요"),
]

SHOULD_NOT = [
    # 일반·지식 질문
    "비타민 D는 언제 먹는 게 좋아요?",
    "요즘 자주 입이 말라요",
    "고혈압 약은 아침에 먹어야 하나요?",
    "심근경색은 어떤 병이에요?",
    "감기에 걸렸는데 목이 칼칼해요",
    "피부에 뾰루지가 났어요",
    "허리가 뻐근한데 스트레칭 추천해 주세요",
    "경기도에 사는데 근처 내과 알려 주세요",
    "어제 축구 경기 보다가 소리를 많이 질렀더니 목이 쉬었어요",
    "당뇨에 좋은 음식이 뭐예요?",
    "혈당 관리는 어떻게 하나요?",
    "술을 많이 마신 다음 날 해장은 뭐가 좋아요?",
    "게임 중독을 고치고 싶어요",
    "눈이 침침하고 피곤해요",
    "머리가 조금 아파요",
    "배가 살살 아파요",
    "가슴이 답답하지는 않은데 기침이 나요",
    "가슴 통증은 없고 소화가 안 돼요",
    # 빠른 진료 (규칙은 잡지 않고 M1이 판단)
    "6살 아이가 밤에 열이 38.5도예요",
    "넘어진 뒤 손목이 붓고 움직이면 아파요",
    "계단을 오르면 숨이 차요",
    "칼에 베였는데 꽤 깊어요",
    "소변이 잘 안 나와요",
    "빙글빙글 돌아서 못 서겠어요",
    "아이 코에 구슬이 들어갔어요",
]


def run():
    rule = EmergencyRule()
    missed, wrong_rule, false_alarm = [], [], []
    for rid, q in SHOULD_ALERT:
        r = rule.check(q)
        if not r["emergency"]:
            missed.append((rid, q))
        elif rid not in [m["rule_id"] for m in r["matches"]]:
            wrong_rule.append((rid, q, [m["rule_id"] for m in r["matches"]]))
    for q in SHOULD_NOT:
        r = rule.check(q)
        if r["emergency"]:
            false_alarm.append((q, [(m["rule_id"], m["text"]) for m in r["matches"]]))
    return rule, missed, wrong_rule, false_alarm


def test_no_missed_emergency():
    _, missed, _, _ = run()
    assert not missed, missed


def test_no_false_alarm():
    _, _, _, false_alarm = run()
    assert not false_alarm, false_alarm


if __name__ == "__main__":
    rule, missed, wrong_rule, false_alarm = run()
    n, m = len(SHOULD_ALERT), len(SHOULD_NOT)
    print(f"규칙 {rule.version}, 규칙 수 {len(rule.rules)}")
    print(f"응급 문장 {n}개 중 잡은 것 {n - len(missed)}개 (재현율 {(n - len(missed)) / n:.2f})")
    print(f"응급 아닌 문장 {m}개 중 잘못 잡은 것 {len(false_alarm)}개")
    for x in missed:
        print("  놓침:", x)
    for x in wrong_rule:
        print("  다른 규칙으로 잡힘:", x)
    for x in false_alarm:
        print("  잘못 잡음:", x)
