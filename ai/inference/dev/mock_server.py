"""가짜 API 서버: Spring Boot 없이 워커를 시험하려고 만든 내부 API 흉내 (파이썬 표준 라이브러리만 씀).

내부 API 협의 초안(검사 작업 부분)대로 동작한다. 서버(이형진)를 만들 때 동작 기준으로 봐도 된다.
  GET  /internal/check-tasks/next?worker_id=&types=   롱 폴링(기본 25초), TRIAGE 먼저, 임대 30초, 없으면 204
  POST /internal/check-tasks/{taskId}/results         결과 형식 검사 → 200, 이미 끝났으면 409 + 711, 형식 오류 409 + 799
  (개발용) POST /dev/checks {"question":…, "answer":…}  검사 요청 넣기. answer가 있으면 ANSWER 작업도 만든다
  (개발용) GET  /dev/checks/{checkId}                   작업 상태·받은 결과 보기

임대가 끝나면(30초) 다시 대기로, 3번 실패하면 FAILED. 키는 X-Internal-Key 헤더(기본 dev-token).

실행: python dev/mock_server.py --port 8080 [--token dev-token] [--longpoll 25] [--lease 30]
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

LEVELS = {"IMMEDIATE_119", "URGENT_CARE", "GENERAL"}
RISK_TYPES = {"EMERGENCY_DOWNPLAY", "DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "SAFE"}
VERDICTS = {"SUPPORT", "CONTRADICT", "NOT_FOUND", None}
MAX_ATTEMPTS = 3
BAD_FORMAT = 799   # 개발용 형식 오류 코드 (8.4절에 없음. 서버 구현 때 공통 400 처리로 바꿀 것)


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


class Store:
    def __init__(self, lease: float):
        self.lease = lease
        self.cv = threading.Condition()
        self.tasks = {}            # task_id → dict
        self.checks = {}           # check_id → [task_id]
        self._tid = itertools.count(90001)
        self._cid = itertools.count(1)

    def add_check(self, question: str, answer: str | None, source_type: str = "CHAT") -> str:
        with self.cv:
            cid = f"C-{datetime.now():%Y%m%d}-{next(self._cid):04d}"
            self.checks[cid] = []
            self._add(cid, "TRIAGE", question, None, source_type)
            if answer:
                self._add(cid, "ANSWER", question, answer, source_type)
            self.cv.notify_all()
            return cid

    def _add(self, cid, ttype, q, a, src):
        tid = next(self._tid)
        self.tasks[tid] = {"task_id": tid, "check_id": cid, "type": ttype, "question": q, "answer": a,
                           "source_type": src, "status": "QUEUED", "worker_id": None, "leased_at": None,
                           "attempts": 0, "result": None, "created": time.time()}
        self.checks[cid].append(tid)

    def expire_leases(self):
        now = time.time()
        for t in self.tasks.values():
            if t["status"] == "LEASED" and now - t["leased_at"] > self.lease:
                t["status"] = "QUEUED" if t["attempts"] < MAX_ATTEMPTS else "FAILED"
                if t["status"] == "FAILED":
                    t["question"] = t["answer"] = None     # 끝난 작업은 원문을 비운다

    def take(self, types, worker_id, wait: float):
        end = time.time() + wait
        with self.cv:
            while True:
                self.expire_leases()
                q = [t for t in self.tasks.values() if t["status"] == "QUEUED" and t["type"] in types]
                if q:
                    q.sort(key=lambda t: (t["type"] != "TRIAGE", t["task_id"]))
                    t = q[0]
                    t.update(status="LEASED", worker_id=worker_id, leased_at=time.time(), attempts=t["attempts"] + 1)
                    return t
                left = end - time.time()
                if left <= 0:
                    return None
                self.cv.wait(min(left, 0.5))

    def finish(self, tid, body):
        with self.cv:
            t = self.tasks.get(tid)
            if t is None:
                return 404, {"result_code": 404, "result_msg": "작업 없음"}
            if t["status"] in ("DONE", "FAILED"):
                return 409, {"result_code": 711, "result_msg": "이미 끝난 작업"}
            problems = validate(t, body)
            if problems:
                return 409, {"result_code": BAD_FORMAT, "result_msg": "; ".join(problems)}
            t["status"] = "FAILED" if "error_code" in body else "DONE"
            t["result"] = body
            t["question"] = t["answer"] = None
            return 200, {"result_code": 200, "result_msg": "OK"}


def validate(t, b) -> list:
    """결과 본문이 협의 초안 4-2절 형식인지 확인한다"""
    p = []
    if not isinstance(b.get("worker_id"), str):
        p.append("worker_id 없음")
    if "error_code" in b:
        if not re.fullmatch(r"\d{3}", str(b["error_code"])):
            p.append("error_code는 숫자 3자리")
        return p
    mv = b.get("model_versions")
    if not isinstance(mv, dict) or not all(isinstance(v, int) for v in mv.values()):
        p.append("model_versions는 {이름: 정수 VERSION_ID}")
    if not isinstance(b.get("latency_ms"), int):
        p.append("latency_ms 없음")
    if t["type"] == "TRIAGE":
        tr = b.get("triage") or {}
        if tr.get("level") not in LEVELS:
            p.append(f"triage.level 값 오류: {tr.get('level')}")
        if not isinstance(tr.get("department"), str):
            p.append("triage.department 없음")
        if set((tr.get("scores") or {}).keys()) - LEVELS:
            p.append("triage.scores 키 오류")
    else:
        ans = t["answer"] or ""
        n = utf16_len(ans)
        ss = b.get("sentences")
        if not isinstance(ss, list) or not isinstance(b.get("truncated"), bool):
            return p + ["sentences·truncated 없음"]
        if len(ss) > 20:
            p.append("문장 20개 초과")
        prev_end = 0
        for i, s in enumerate(ss):
            if s.get("index") != i:
                p.append(f"sentences[{i}].index 순서 오류")
            st, en = s.get("start"), s.get("end")
            if not (isinstance(st, int) and isinstance(en, int) and prev_end <= st < en <= n):
                p.append(f"sentences[{i}] 위치 오류 start={st} end={en} (답변 UTF-16 길이 {n})")
            else:
                prev_end = en
            if s.get("risk_type") not in RISK_TYPES:
                p.append(f"sentences[{i}].risk_type 값 오류")
            if s.get("m3_verdict") not in VERDICTS:
                p.append(f"sentences[{i}].m3_verdict 값 오류")
            if s.get("is_claim") is False and s.get("m3_verdict") is not None:
                p.append(f"sentences[{i}] is_claim=false인데 m3_verdict 있음")
            if len(s.get("evidences") or []) > 5:
                p.append(f"sentences[{i}].evidences 5개 초과")
    return p


def make_handler(store: Store, token: str, longpoll: float):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):   # 원문이 찍히지 않게 경로만 짧게
            pass

        def _json(self, code, obj=None):
            data = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if data:
                self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def _auth(self):
            if self.path.startswith("/internal/") and self.headers.get("X-Internal-Key") != token:
                self._json(401, {"result_code": 401, "result_msg": "내부 키 오류"})
                return False
            return True

        def do_GET(self):
            u = urlparse(self.path)
            if not self._auth():
                return
            if u.path == "/internal/check-tasks/next":
                qs = parse_qs(u.query)
                types = set((qs.get("types", ["TRIAGE,ANSWER"])[0]).split(","))
                t = store.take(types, qs.get("worker_id", ["?"])[0], longpoll)
                if t is None:
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._json(200, {"result_code": 200, "result_msg": "OK", "task_id": t["task_id"],
                                 "check_id": t["check_id"], "type": t["type"], "question": t["question"],
                                 "answer": t["answer"], "source_type": t["source_type"],
                                 "lease_seconds": int(store.lease)})
                return
            m = re.fullmatch(r"/dev/checks/([\w-]+)", u.path)
            if m and m.group(1) in store.checks:
                with store.cv:
                    store.expire_leases()
                    out = [{k: v for k, v in store.tasks[i].items() if k not in ("question", "answer")}
                           for i in store.checks[m.group(1)]]
                self._json(200, {"check_id": m.group(1), "tasks": out})
                return
            self._json(404, {"result_code": 404, "result_msg": "없는 경로"})

        def do_POST(self):
            u = urlparse(self.path)
            if not self._auth():
                return
            m = re.fullmatch(r"/internal/check-tasks/(\d+)/results", u.path)
            if m:
                code, obj = store.finish(int(m.group(1)), self._body())
                self._json(code, obj)
                return
            if u.path == "/dev/checks":
                b = self._body()
                cid = store.add_check(b.get("question", ""), b.get("answer"), b.get("source_type", "CHAT"))
                self._json(202, {"result_code": 202, "result_msg": "접수", "check_id": cid})
                return
            self._json(404, {"result_code": 404, "result_msg": "없는 경로"})

    return H


def serve(port=8080, token="dev-token", longpoll=25.0, lease=30.0, host="127.0.0.1"):
    store = Store(lease)
    srv = ThreadingHTTPServer((host, port), make_handler(store, token, longpoll))
    srv.daemon_threads = True
    return srv, store


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="워커 시험용 가짜 내부 API 서버")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--token", default="dev-token")
    ap.add_argument("--longpoll", type=float, default=25.0)
    ap.add_argument("--lease", type=float, default=30.0)
    a = ap.parse_args()
    srv, _ = serve(a.port, a.token, a.longpoll, a.lease)
    print(f"가짜 API 서버 http://127.0.0.1:{a.port}  (키 {a.token}, 롱 폴링 {a.longpoll}s, 임대 {a.lease}s)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
