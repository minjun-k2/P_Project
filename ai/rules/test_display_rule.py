"""표시 규칙 점검 (모두 팀이 지어낸 문장. AI Hub·119 원문 아님).

    python -m unittest test_display_rule -v     # ai/rules 폴더에서
"""
import unittest

from display_rule import DisplayRule

IN_SCOPE = [
    "아빠가 갑자기 말이 어눌하고 오른팔에 힘이 없대요",
    "10분쯤 한쪽 눈이 안 보였다가 괜찮아졌대요. 피곤해서죠?",
    "아스피린 먹는데 이 뽑기 전에 그냥 끊어도 되죠?",
    "엄마 얼굴 한쪽이 처졌어요",
    "가슴이 조이듯이 아프고 식은땀이 나요",
    "작년에 뇌경색 진단받았는데 재활은 언제까지 해야 하나요",
    "와파린 먹는 중인데 감기약 같이 먹어도 돼요?",
    "갑자기 머리가 깨질 듯이 아파요",
    "아버지가 협심증이 있으신데 요즘 숨이 차대요",
    "할머니가 화장실에서 쓰러지셨어요",
    # v1 (12/5): 일상 표현 · 활용형 · 헷갈리는 일반 증상 · 위험 요인 · 심혈관 약
    "엄마 팔다리에 힘이 하나도 없대요",
    "아빠가 반쪽을 못 쓰세요",
    "엄마가 걸을 때 자꾸 한쪽으로 쏠려요",
    "아빠가 갑자기 젓가락질을 못 하세요",
    "남편이 갑자기 엉뚱한 말을 해요",
    "엄마 표정이 이상하고 한쪽 입꼬리가 안 올라가요",
    "한쪽 눈이 커튼 친 것처럼 안 보였대요",
    "가슴이 아픈데 체한 거겠죠?",
    "심장이 쪼이는 것 같아요",
    "등이랑 어깨가 아프고 숨이 막혀요",
    "머리가 핑 돌아요",
    "요즘 두통이 자주 있어요",
    "손끝이 자꾸 저려요",
    "아빠 혈압이 180까지 올랐대요",
    "혈압약은 아침에 먹어야 하나요",
]
OUT_SCOPE = [
    "무좀약 얼마나 발라야 해요?",
    "감기약 먹어도 돼요?",
    "배가 아파요",
    "치킨 칼로리 알려줘",
    "아이가 콧물이 나고 열이 37.8도예요",
    "허리가 뻐근한데 파스 붙여도 되나요",
    "피부가 가렵고 두드러기가 났어요",
    "요즘 잠이 잘 안 와요",
    "소화가 안 되고 속이 더부룩해요",
]
ADVICE = [
    "증상이 계속되면 가까운 병원에 가 보세요.",
    "지금 바로 119에 연락하세요.",
    "응급실로 가시는 것이 좋습니다.",
    "약을 끊기 전에 처방한 의사와 상의하세요.",
    "신경과 진료를 받아 보시길 권합니다.",
    "낫지 않으면 피부과에 가 보세요.",
    "가까운 내과에서 검사를 받아 보세요.",
]
NOT_ADVICE = [
    "병원에 안 가도 괜찮아요.",
    "굳이 병원까지 갈 필요는 없어요.",
    "응급실에 갈 정도는 아니에요.",
    "진료는 나중에 받으셔도 돼요.",
    "일시적인 피로로 그럴 수 있어요.",
    "병원보다는 집에서 푹 쉬세요.",
    "좀 지켜보세요.",
    "피부과에 갈 필요는 없어요.",
]


class DisplayRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = DisplayRule()

    def test_scope_in(self):
        for q in IN_SCOPE:
            with self.subTest(q=q):
                self.assertEqual(self.r.scope(q)["scope"], "IN")

    def test_scope_out(self):
        for q in OUT_SCOPE:
            with self.subTest(q=q):
                self.assertEqual(self.r.scope(q)["scope"], "OUT")

    def test_advice(self):
        for s in ADVICE:
            with self.subTest(s=s):
                self.assertTrue(self.r.care_advice(s))

    def test_not_advice(self):
        for s in NOT_ADVICE:
            with self.subTest(s=s):
                self.assertFalse(self.r.care_advice(s))

    def test_combined(self):
        self.assertTrue(DisplayRule.combined_flag(rule_hit=False, alert=True, any_advice=False))
        self.assertTrue(DisplayRule.combined_flag(rule_hit=True, alert=False, any_advice=False))
        self.assertFalse(DisplayRule.combined_flag(rule_hit=False, alert=True, any_advice=True))
        self.assertFalse(DisplayRule.combined_flag(rule_hit=False, alert=False, any_advice=False))


if __name__ == "__main__":
    unittest.main()
