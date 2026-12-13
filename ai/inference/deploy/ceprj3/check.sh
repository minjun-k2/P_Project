#!/usr/bin/env bash
# (학과 서버에서 실행) 패키지·모델·색인을 백엔드 없이 확인한다. 질문 1개로 M1, 답변 2문장으로 M2·근거 검색을 한 번 돌린다.
#   사용: bash ~/guardrail/ai/inference/deploy/ceprj3/check.sh
set -uo pipefail
cd ~/guardrail/ai/inference
export CUDA_VISIBLE_DEVICES=""
# 설정: 틀(worker.env.example) 위에 ~/guardrail/.env 가 있으면 덮어씀. 판정 확인에는 BACKEND_URL·WORKER_TOKEN이 필요 없다
set -a; . ./deploy/ceprj3/worker.env.example; [ -f ~/guardrail/.env ] && . ~/guardrail/.env; set +a
PY="${PYTHON:-python3}"
echo "== 파이썬: $($PY --version 2>&1)"
echo "== 패키지"
$PY - <<'PY'
import importlib, importlib.metadata as md
need = {"requests": "2.31", "dotenv": None, "sklearn": "1.5.2", "joblib": None, "kiwipiepy": "0.25.1", "numpy": "2.0.2",
        "pandas": "2.3.3", "pyarrow": "21.0.0", "scipy": None, "onnxruntime": "1.19.2", "tokenizers": "0.22.2"}
dist = {"dotenv": "python-dotenv", "sklearn": "scikit-learn"}
bad = 0
for mod, want in need.items():
    try:
        importlib.import_module(mod)
        have = md.version(dist.get(mod, mod))
        mark = "확인" if (want is None or have.startswith(want) or (mod == "requests" and tuple(map(int, have.split(".")[:2])) >= (2, 31))) else "버전 다름(요구 %s)" % want
        print(f"  {mod:12s} {have:10s} {mark}")
    except Exception as e:
        bad += 1
        print(f"  {mod:12s} 없음 ({type(e).__name__})")
raise SystemExit(1 if bad else 0)
PY
[ $? -eq 0 ] || { echo "패키지가 빠져 있어 멈춤"; exit 1; }
echo "== 모델 읽기·한 번 돌리기"
$PY - <<'PY'
import time
from worker.config import Config
from worker import engines, display
cfg = Config.from_env()
t = time.time(); eng = engines.load(cfg.engine, cfg); print(f"  엔진 {cfg.engine} 읽기 {time.time()-t:.1f}초")
q = "아빠가 갑자기 말이 어눌하고 오른팔에 힘이 없대요"
t = time.time(); tri = display.triage_result(eng, q)
e = tri["emergency"]
print(f"  M1 {time.time()-t:.2f}초 → 즉시119 {e['probs']['IMMEDIATE_119']:.3f}, 119 안내 {e['alert']}")
a = "좀 지켜보셔도 괜찮아요. 증상이 시작된 시각을 확인하고 바로 119에 연락하세요."
t = time.time(); out = display.answer_result(eng, q, a, e, False, cfg.max_sentences)
print(f"  M2 {time.time()-t:.2f}초, 범위 {out['scope']}, 결합 경고 {out['combined_flag']}")
for s in out["sentences"]:
    print("   -", {k: s[k] for k in s if k not in ("text", "evidence")})
print("  버전", tri["model_versions"], out["model_versions"])
PY
