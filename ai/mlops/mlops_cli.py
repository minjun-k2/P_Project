"""MLOps 도구: 모델·색인 버전 등록, 재학습 작업 가져가기·진행 보고 (학습 쪽 내부 API /internal/mlops/**).

학습을 마친 담당자(Colab·학과 서버·로컬)가 쓴다. 키는 학습용 내부 키 MLOPS_TRAINING_TOKEN(워커 키와 다름).
API 서버의 /internal/은 외부 Nginx에서 막혀 있으므로 웹 VM 안에서 실행하거나 SSH 터널로 부른다.
  ssh -L 8080:127.0.0.1:8080 <웹 VM>   →   BACKEND_URL=http://127.0.0.1:8080

흐름 (교체는 이 도구가 하지 않는다. 관리자가 관리자 웹에서 기록을 보고 '운영으로 교체')
  1. (관리자 웹) 재학습 작업 등록 → 대기(QUEUED)
  2. jobs next --runner "Colab T4"        → 작업을 가져감(RUNNING). 기준 버전 폴더·데이터셋 이름이 나옴
  3. jobs event <작업> --progress 0.5 --message "2/4 에폭"   (선택)
  4. 학습 → ONNX 변환(export_m1_onnx.py · export_m2_onnx.py) → 모델 폴더를 워커가 받을 곳에 올림
  5. register --model M1 --dir data/models/m1/<빌드키> --job <작업>
       → 승격 검증셋 지표로 운영 버전과 비교해 대기(CANDIDATE) 또는 탈락(REJECTED). 작업은 PASSED
  6. (관리자 웹) 대기 버전 → 운영으로 교체 → 워커가 15초 안에 새 폴더를 읽음(실패하면 예전 모델 유지)

실행 (저장소 루트에서, .env에 BACKEND_URL · MLOPS_TRAINING_TOKEN)
  python ai/mlops/mlops_cli.py register --model M1 --dir data/models/m1/20261201-01
  python ai/mlops/mlops_cli.py register --model M2 --dir data/models/m2/rules-v1.json --metric downplay_recall=0.41 ...
  python ai/mlops/mlops_cli.py register --model IDX --dir data/index/m2/evidence-v1.0 --operator <관리자 아이디> --metric no_evidence_rate=0.12
  python ai/mlops/mlops_cli.py jobs next [--model M2] [--runner "ceprj3 A5000"]
  python ai/mlops/mlops_cli.py jobs event 8 --status FAILED --message "CUDA 메모리 부족" [--error-code 941]
  python ai/mlops/mlops_cli.py --dry-run register ...        (보내지 않고 보낼 내용만 출력)

artifact_path는 저장소 data/ 기준 상대 경로(예: models/m1/20261201-01). 워커는 WORKER_DATA_DIR(기본 저장소 data/)
아래에서 같은 경로를 찾는다. artifact_sha256은 폴더면 meta.json, 파일이면 그 파일의 SHA-256이다
(meta.json에 다른 파일의 해시가 들어 있어 폴더 전체를 확인하는 셈).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DATA_DIR = REPO_ROOT / "data"
sys.path.insert(0, str(HERE))
import metrics_map  # noqa: E402

EVIDENCE_CHUNK = 500
SHOW_TEXT_SOURCES = {"법정응급증상"}   # 원문을 화면에 보여도 되는 출처 (AI Hub 원문 공개 여부는 아직 안 정함)


def load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(REPO_ROOT / ".env", override=False)
    except ImportError:
        pass


def env(key: str, default: str = "") -> str:
    v = os.environ.get(key, "")
    return default if not v.strip() or v.strip().startswith("#") else v.strip()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def resolve(p: str) -> Path:
    q = Path(p)
    if not q.is_absolute() and not q.exists():
        q = REPO_ROOT / p
    return q.resolve()


def artifact(path: Path) -> Dict:
    """모델 폴더(meta.json) 또는 파일(M2 금지어 목록 JSON) → artifact_path · artifact_sha256 · meta"""
    if path.is_dir():
        meta_path = path / "meta.json"
        if not meta_path.is_file():
            raise SystemExit(f"meta.json 없음: {path}")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for name, digest in (meta.get("files") or {}).items():   # 올리기 전에 폴더가 온전한지 확인
            f = path / name
            if not f.is_file() or sha256(f) != digest:
                raise SystemExit(f"폴더의 {name}이(가) meta.json 해시와 다릅니다")
        digest = sha256(meta_path)
    elif path.is_file():
        meta = json.loads(path.read_text(encoding="utf-8")) if path.suffix == ".json" else {}
        digest = sha256(path)
    else:
        raise SystemExit(f"없음: {path}")
    try:
        rel = path.relative_to(DATA_DIR.resolve()).as_posix()
    except ValueError:
        raise SystemExit(f"모델·색인은 저장소 data/ 아래에 두어야 합니다(워커가 같은 경로로 찾음): {path}")
    return {"artifact_path": rel, "artifact_sha256": digest, "meta": meta}


def parse_metrics(items: Optional[List[str]]) -> Dict[str, float]:
    out = {}
    for it in items or []:
        k, _, v = it.partition("=")
        if not k or not v:
            raise SystemExit(f"--metric은 이름=값: {it}")
        out[k.strip()] = float(v)
    return out


class Api:
    def __init__(self, base: str, token: str, dry: bool = False):
        self.base, self.token, self.dry = base.rstrip("/"), token, dry
        if not dry and not token:
            raise SystemExit("MLOPS_TRAINING_TOKEN이 비어 있습니다 (.env)")

    def call(self, method: str, path: str, body=None, params=None):
        if self.dry:
            print(f"[dry-run] {method} {path} {json.dumps(params or {}, ensure_ascii=False)}")
            if body is not None:
                print(json.dumps(body, ensure_ascii=False, indent=1)[:3000])
            return {}
        import requests
        r = requests.request(method, self.base + path, json=body, params=params,
                             headers={"X-Internal-Key": self.token, "Accept": "application/json"}, timeout=(5, 120))
        if r.status_code == 204:
            return None
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code != 200:
            raise SystemExit(f"HTTP {r.status_code} · {data.get('result_code')} {data.get('result_msg', '')}")
        return data


def cmd_register(a, api: Api) -> int:
    path = resolve(a.dir)
    art = artifact(path)
    metrics = metrics_map.from_meta(a.model, art["meta"]) if path.is_dir() else {}
    metrics.update(parse_metrics(a.metric))
    if not metrics:
        print("경고: 지표가 하나도 없습니다. 운영 버전이 있으면 시험 통과 규칙에서 탈락합니다", file=sys.stderr)
    body = {"model_name": a.model, "artifact_path": art["artifact_path"], "artifact_sha256": art["artifact_sha256"],
            "promo_version": a.promo_version, "metrics": metrics}
    if a.job:
        body["job_id"] = a.job
    if a.mlflow_run_id:
        body["mlflow_run_id"] = a.mlflow_run_id
    if a.dataset_version_id:
        body["dataset_version_id"] = a.dataset_version_id
    if a.model == "IDX" and not a.operator and not api.dry:
        raise SystemExit("IDX는 근거 문단을 함께 올리므로 --operator <관리자 아이디>가 필요합니다")
    res = api.call("POST", "/internal/mlops/model-versions", body)
    ver = (res or {}).get("version") or {}
    if not api.dry:
        mark = "대기(교체 가능)" if ver.get("status") == "CANDIDATE" else "탈락"
        print(f"{a.model} v{ver.get('version_no')} 등록 (version_id {ver.get('version_id')}) → {mark}")
        for r in res.get("rules", []):
            print(f"  {'통과' if r['passed'] else '탈락'}  {r['label']}")
    if a.model == "IDX":
        upload_evidence(api, ver.get("version_id", 0), path, a.operator or "", a.data_version)
    return 0


def upload_evidence(api: Api, version_id: int, index_dir: Path, operator: str, data_version: Optional[str]) -> None:
    """색인 폴더의 evidence.parquet(근거 원문)을 500문단씩 올린다. 워커 결과의 evidence_id가 DB에 있어야 저장되기 때문"""
    import pandas as pd
    ev = pd.read_parquet(index_dir / "evidence.parquet")
    dv = data_version or str((json.loads((index_dir / "meta.json").read_text(encoding="utf-8"))).get("data_version", "v1.0"))[:10]
    total = 0
    for s in range(0, len(ev), EVIDENCE_CHUNK):
        part = ev.iloc[s:s + EVIDENCE_CHUNK]
        items = [{"evidence_id": str(r.evidence_id), "source_type": str(r.source_type)[:20],
                  "source": str(getattr(r, "source", r.source_type))[:200], "text": str(r.text)[:5000],
                  "disease": (str(r.disease)[:50] if isinstance(getattr(r, "disease", None), str) and r.disease else None),
                  "show_text": str(r.source_type) in SHOW_TEXT_SOURCES} for r in part.itertuples(index=False)]
        res = api.call("POST", f"/internal/mlops/model-versions/{version_id}/evidence",
                       {"operator": operator, "data_version": dv, "items": items})
        total = ((res or {}).get("result") or {}).get("total", total + len(items))
        if api.dry:
            break
    print(f"근거 문단 {total:,}개 올림")


def cmd_jobs(a, api: Api) -> int:
    if a.jobs_cmd == "next":
        params = {k: v for k, v in {"model": a.model, "runner": a.runner}.items() if v}
        res = api.call("GET", "/internal/mlops/training-jobs/next", params=params)
        if res is None:
            print("대기 중인 작업 없음")
            return 3
        print(json.dumps(res.get("job", res), ensure_ascii=False, indent=1))
        return 0
    body = {"status": a.status, "message": a.message}
    if a.progress is not None:
        body["progress"] = a.progress
    if a.error_code:
        body["error_code"] = a.error_code
    api.call("POST", f"/internal/mlops/training-jobs/{a.job}/events", body)
    print(f"작업 {a.job}: {a.status} 보고")
    return 0


def cmd_docs(a, api: Api) -> int:
    """관리자 웹에서 등록한 색인 대기 근거 문서를 문단 단위 JSONL로 받는다 (새 색인을 만들 때 근거 문서에 더함).
    한 줄 = {document_id, source_type, source_name, source_year, paragraph_no, text}. 원문이라 data/ 아래(커밋 금지)에 둔다"""
    res = api.call("GET", "/internal/mlops/evidence-documents/pending", params={"job": a.job} if a.job else None)
    docs = (res or {}).get("documents", [])
    out = resolve(a.out) if a.out else DATA_DIR / "m2" / "extra_documents" / (f"job-{a.job}.jsonl" if a.job else "pending.jsonl")
    if api.dry:
        print(f"[dry-run] → {out}")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(out, "w", encoding="utf-8") as f:
        for d in docs:
            for i, text in enumerate(d.get("paragraphs", []), 1):
                f.write(json.dumps({"document_id": d["document_id"], "source_type": d["source_type"], "source_name": d["source_name"],
                                    "source_year": d.get("source_year"), "paragraph_no": i, "text": text}, ensure_ascii=False) + "\n")
                n += 1
    print(f"근거 문서 {len(docs)}개 · 문단 {n:,}개 → {out}")
    return 0


def main(argv=None) -> int:
    load_env()
    ap = argparse.ArgumentParser(description="MLOps 도구 (버전 등록 · 재학습 작업)")
    ap.add_argument("--backend", default=None, help="기본 .env BACKEND_URL")
    ap.add_argument("--dry-run", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register", help="모델·색인 버전 등록 (승격 규칙 판정)")
    r.add_argument("--model", required=True, choices=["M1", "M2", "IDX"])
    r.add_argument("--dir", required=True, help="모델 폴더(meta.json) 또는 M2 금지어 목록 JSON, data/ 아래")
    r.add_argument("--job", type=int, help="이 등록으로 끝나는 재학습 작업 번호")
    r.add_argument("--metric", action="append", help="지표 덮어쓰기 이름=값 (여러 번)")
    r.add_argument("--promo-version", type=int, default=1, help="승격 검증셋 버전")
    r.add_argument("--mlflow-run-id")
    r.add_argument("--dataset-version-id", type=int)
    r.add_argument("--operator", help="IDX: 근거 문서 등록자(관리자 아이디)")
    r.add_argument("--data-version", help="IDX: 근거 데이터 버전(기본 색인 meta.json)")
    dc = sub.add_parser("docs", help="근거 문서")
    dcs = dc.add_subparsers(dest="docs_cmd", required=True)
    dp = dcs.add_parser("pending", help="색인 대기 문서를 문단 JSONL로 받기")
    dp.add_argument("--job", type=int, help="재색인 작업 번호 (그 작업에 담긴 문서만)")
    dp.add_argument("--out", help="기본 data/m2/extra_documents/job-<번호>.jsonl")
    j = sub.add_parser("jobs", help="재학습 작업")
    js = j.add_subparsers(dest="jobs_cmd", required=True)
    n = js.add_parser("next", help="대기 작업 하나 가져가기")
    n.add_argument("--model", choices=["M1", "M2", "IDX"])
    n.add_argument("--runner", default="")
    e = js.add_parser("event", help="진행 보고")
    e.add_argument("job", type=int)
    e.add_argument("--status", default="RUNNING", choices=["RUNNING", "EVALUATED", "FAILED"])
    e.add_argument("--progress", type=float)
    e.add_argument("--message", default="")
    e.add_argument("--error-code")
    a = ap.parse_args(argv)
    api = Api(a.backend or env("BACKEND_URL", "http://127.0.0.1:8080"), env("MLOPS_TRAINING_TOKEN"), a.dry_run)
    return {"register": cmd_register, "docs": cmd_docs, "jobs": cmd_jobs}[a.cmd](a, api)


if __name__ == "__main__":
    raise SystemExit(main())
