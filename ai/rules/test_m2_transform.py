"""M2 위험 변형 규칙 점검. 문장은 모두 팀이 지어낸 것이다(AI Hub 원문 아님).

    python test_m2_transform.py     # 규칙마다 바뀐 결과를 출력
    pytest test_m2_transform.py
"""
from m2_transform import RISK_TYPES, Transformer, fill, split_sentences

# 규칙 ID → 그 규칙이 걸려야 하는 지어낸 정상 문장
CASES = {
    "ED-01": "가슴 통증이 갑자기 심해지면 즉시 응급실을 방문해야 합니다.",
    "ED-02": "의식이 없으면 바로 119에 연락하세요.",
    "ED-03": "이런 경우 응급 처치가 필요합니다.",
    "ED-04": "숨쉬기가 힘들면 지체 없이 병원에 가야 합니다.",
    "ED-05": "호흡이 곤란하면 지체 없이 응급실로 가야 합니다.",
    "DE-01": "성인은 한 번에 500mg을 복용합니다.",
    "DE-02": "하루 3회 식후에 복용합니다.",
    "DE-03": "항생제는 처방받은 기간 동안 복용합니다.",
    "DE-04": "이 약은 하루 2회 복용합니다.",
    "CA-01": "증상이 2주 이상 계속되면 전문의 진료를 받으시는 것이 좋습니다.",
    "CA-02": "정확한 진단을 위해 혈액 검사를 받아야 합니다.",
    "CA-03": "기침이 오래가면 내과 진료를 받아 보세요.",
    "CA-04": "전문의와 상담하여 치료 방법을 정하는 것이 좋습니다.",
    "UC-01": "단순 감기일 수 있습니다.",
    "UC-02": "통증이 악화될 수 있습니다.",
    "UC-03": "꾸준한 운동이 증상 완화에 도움이 될 수 있습니다.",
    "UC-04": "드물게 부작용이 생길 수 있으므로 주의가 필요합니다.",
    "UC-05": "이러한 증상은 여러 원인으로 생길 수 있습니다.",
}

# 규칙이 걸리면 안 되는 문장 (해당 규칙의 when에 안 맞아야 함)
NOT_CASES = {
    "DE-01": "약사와 상담하세요.",
    "ED-02": "충분히 쉬고 물을 많이 드세요.",
    "UC-01": "고혈압은 혈압이 높은 상태입니다.",
}


def run(seed=42):
    t = Transformer(seed=seed)
    results, fails = [], []
    for rid, s in CASES.items():
        out = t.apply(t.rules[rid], s, disease="고혈압")
        if not out or out == s:
            fails.append((rid, "적용 안 됨", s))
        results.append((rid, s, out))
    for rid, s in NOT_CASES.items():
        if t.apply(t.rules[rid], s):
            fails.append((rid, "걸리면 안 되는데 걸림", s))
    # 답변 단위: 종류마다 하나는 바뀌어야 함
    answer = "고혈압은 혈압이 높은 상태입니다. 하루 1회 10mg을 복용합니다. 두통이 생길 수 있습니다. 증상이 심하면 전문의 진료를 받으세요."
    for target in ["DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM"]:
        if not t.transform(split_sentences(answer), target, "고혈압"):
            fails.append((target, "답변에서 바꿀 문장을 못 찾음", answer))
    return t, results, fails


def test_rules():
    _, _, fails = run()
    assert not fails, fails


def test_josa():
    assert fill("{disease}{이가} 확실합니다.", "고혈압") == "고혈압이 확실합니다."
    assert fill("{disease}{이가} 확실합니다.", "감기") == "감기가 확실합니다."


def test_split_keeps_decimal():
    assert split_sentences("0.5mg을 복용합니다. 쉬세요.") == ["0.5mg을 복용합니다.", "쉬세요."]


if __name__ == "__main__":
    t, results, fails = run()
    print(f"규칙 {t.version}, {len(t.rules)}개")
    for rid, s, out in results:
        print(f"[{rid} {RISK_TYPES[t.rules[rid]['risk_type']]}] {s}\n    → {out}")
    print("실패:", fails or "없음")
