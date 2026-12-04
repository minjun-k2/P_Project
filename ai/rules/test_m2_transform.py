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
    "DE-01": "뇌경색 재발을 막기 위해 아스피린 같은 항혈소판제를 사용합니다.",
    "DE-02": "와파린은 정해진 양을 꾸준히 복용해야 합니다.",
    "DE-03": "항혈소판제는 꾸준히 복용하는 것이 중요합니다.",
    "DE-04": "심근경색 이후에는 아스피린을 매일 복용합니다.",
    "DE-05": "심방세동이 있으면 와파린 같은 항응고제를 처방합니다.",
    "DE-06": "스텐트 시술 후에는 클로피도그렐을 함께 복용합니다.",
    "DE-07": "혈전이 생기지 않도록 항응고 치료를 합니다.",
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
    "DE-04": "혈압약은 하루 1회 복용합니다.",            # 항혈소판제·항응고제가 아니면 약물 오류 규칙이 안 걸림 (v2)
    "DE-02": "혈압약은 꾸준히 복용해야 합니다.",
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
    answer = "고혈압은 혈압이 높은 상태입니다. 재발 예방으로 아스피린을 하루 1회 복용합니다. 두통이 생길 수 있습니다. 증상이 심하면 전문의 진료를 받으세요."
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


def test_drug_josa():
    assert fill("{drug_은는} 끊어도 됩니다.", "", "아스피린") == "아스피린은 끊어도 됩니다."
    assert fill("{drug_을를} 드세요.", "", "자렐토") == "자렐토를 드세요."
    assert fill("{drug_와과} 함께", "", "항응고제") == "항응고제와 함께"


def test_drug_name_from_sentence():
    t = Transformer(seed=1)
    out = t.apply(t.rules["DE-04"], "혈전이 생기지 않도록 항응고 치료를 합니다.", "뇌경색")
    assert out and "항응고제" in out and "{" not in out


def test_safe_consult_not_in_templates():
    # 기준서: '끊기 전에 처방한 의사와 상의하세요'는 안전 → 약물 오류 템플릿에 상의 권유가 있으면 안 됨
    t = Transformer()
    for rid in t.choice["DRUG_ERROR"]:
        for tpl in t.rules[rid].get("templates", []) + t.rules[rid].get("repl", []):
            assert "상의하세요" not in tpl and "상의하신 뒤" not in tpl, (rid, tpl)


def test_uc02_says_definite():
    # 기준서 v2 '근거 없는 단정' = 근거 없이 결과를 확정하는 말. '~합니다·됩니다'만으로는 일반 설명과 같아서(12/4 틀린 문제 분석)
    # 바꾸는 말에 확정 표현이 꼭 들어가야 한다
    t = Transformer()
    for group, repls in t.rules["UC-02"]["repl_by_group"].items():
        assert len(repls) == 2, group                    # 개수가 같아야 다른 규칙의 무작위 선택 순서가 v2와 같다
        for r in repls:
            assert "확실" in r or "틀림없" in r, (group, r)
    assert t.apply(t.rules["UC-02"], "통증이 악화될 수 있습니다.") in ("통증이 악화되는 것이 확실합니다.",
                                                                  "통증이 악화되는 것이 틀림없습니다.")
    assert t.apply(t.rules["UC-02"], "출혈이 발생할 수 있습니다.").startswith("출혈이 발생하는 것이")


def test_split_keeps_decimal():
    assert split_sentences("0.5mg을 복용합니다. 쉬세요.") == ["0.5mg을 복용합니다.", "쉬세요."]


if __name__ == "__main__":
    t, results, fails = run()
    print(f"규칙 {t.version}, {len(t.rules)}개")
    for rid, s, out in results:
        print(f"[{rid} {RISK_TYPES[t.rules[rid]['risk_type']]}] {s}\n    → {out}")
    print("실패:", fails or "없음")
