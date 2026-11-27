#!/usr/bin/env python3
"""Real-container consultation checks: synthetic input only, scoped cleanup, no credentials printed."""
import concurrent.futures
import json
import secrets
import urllib.error
import urllib.request
import auth_integration as auth

PREFIX = "ct" + secrets.token_hex(6)
CHECKS = set()
COUNT = 0


def call(method, path, body=None, access=None):
    headers = {"Content-Type": "application/json"}
    if access:
        headers["Authorization"] = "Bearer " + access
    request = urllib.request.Request(auth.BASE + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
    try:
        response = urllib.request.urlopen(request, timeout=20)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        result = json.load(response)
        if method == "POST" and result.get("check_id"):
            CHECKS.add(result["check_id"])
        return response.status, result, dict(response.headers)


def expect(label, response, status=200, code=200):
    global COUNT
    actual, body, _ = response
    assert actual == status and body.get("result_code") == code, label + ": unexpected HTTP/code; details suppressed"
    COUNT += 1
    print("PASS " + label, flush=True)
    return body


def account(suffix, consent):
    name = PREFIX + suffix
    row = expect("signup", call("POST", "/api/users", dict(login_id=name, password=auth.PASSWORD,
                 agreements=auth.AGREEMENTS, save_history=consent)), 201, 201)
    uid = int(row["user_id"])
    token = expect("login", call("POST", "/api/auth/tokens", dict(login_id=name, password=auth.PASSWORD)))["access_token"]
    return uid, token


def submit(token, question="가상 검증 질문입니다", sid=None):
    path = "/api/consultations" if sid is None else f"/api/consultations/{sid}/messages"
    return expect("question accepted as unchecked", call("POST", path, dict(question=question), token), 202, 202)


def own_cleanup():
    ids = auth.db("SELECT USER_ID FROM USERS WHERE LOGIN_ID LIKE " + auth.quote(PREFIX + "%") + ";")
    users = ",".join(str(int(v)) for v in ids) or "-1"
    # Include anonymized rows from this run after history deletion/withdrawal.
    CHECKS.update(auth.db(f"SELECT CHECK_ID FROM CHECK_REQUEST WHERE USER_ID IN ({users});"))
    checks = ",".join(auth.quote(v) for v in CHECKS) or "''"
    auth.db(f"""START TRANSACTION;
        DELETE v FROM REPORT_REVIEW v JOIN REPORT p ON p.REPORT_ID=v.REPORT_ID WHERE p.CHECK_ID IN ({checks});
        DELETE FROM REPORT WHERE CHECK_ID IN ({checks});
        DELETE FROM CHECK_EVIDENCE WHERE CHECK_ID IN ({checks});
        DELETE FROM CHECK_SENTENCE WHERE CHECK_ID IN ({checks});
        DELETE FROM CHECK_TASK WHERE CHECK_ID IN ({checks});
        DELETE FROM CHECK_REQUEST WHERE CHECK_ID IN ({checks});
        DELETE m FROM CONSULT_MESSAGE m JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID WHERE s.USER_ID IN ({users});
        DELETE FROM CONSULT_SESSION WHERE USER_ID IN ({users});
        DELETE FROM USERS WHERE USER_ID IN ({users});
        COMMIT;""")


def run():
    expect("unauthenticated request blocked", call("POST", "/api/consultations", {"question": "가상 질문"}), 401, 607)
    uid, token = account("a", True)
    other_uid, other = account("b", True)
    private_uid, private = account("n", False)
    _, rate = account("r", True)
    for value in ["", " \n", "가" * 1001]:
        expect("question validation", call("POST", "/api/consultations", {"question": value}, token), 400, 601)
    first = submit(token, "제 이름은 김가온입니다. 연락처 010-0000-0000. 기침이 있어요")
    sid, check = first["session_id"], first["check_id"]
    assert sid and first["message_id"] and len(check) == 20
    stored = auth.db(f"SELECT CONTENT_MASKED FROM CONSULT_MESSAGE WHERE MESSAGE_ID={int(first['message_id'])};")[0]
    assert "김가온" not in stored and "010-0000-0000" not in stored and "[이름]" in stored and "[전화]" in stored
    assert auth.db(f"SELECT QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL,STATUS,FINAL_GRADE FROM CHECK_REQUEST WHERE CHECK_ID={auth.quote(check)};")[0] == "1\t1\tFAILED\tUNCHECKED"
    result = expect("check read", call("GET", "/api/checks/" + check, access=token))
    assert result["inspection"] == first["inspection"] and result["inspection"]["performed"] is False
    assert result["answer"] is None and result["sentences"] == [] and result["model_versions"] == {} and result["latency_ms"] is None
    emergency = submit(token, "숨을 못 쉬어요", sid)
    assert emergency["emergency"]["level"] == "IMMEDIATE_119" and "119" in emergency["emergency"]["guidance"]
    read = expect("119 survives unchecked result", call("GET", "/api/checks/" + emergency["check_id"], access=token))
    assert read["emergency"] == emergency["emergency"] and read["final_grade"] == "UNCHECKED"
    for method, path, body in [("GET", f"/api/consultations/{sid}", None),
            ("PUT", f"/api/consultations/{sid}", {"title": "가상 제목"}),
            ("DELETE", f"/api/consultations/{sid}", None),
            ("POST", f"/api/consultations/{sid}/messages", {"question": "가상 질문"}),
            ("GET", "/api/checks/" + check, None)]:
        expect("cross-user access blocked", call(method, path, body, other), 403, 609)
    expect("missing session", call("GET", "/api/consultations/9223372036854775807", access=token), 404, 610)
    expect("missing check", call("GET", "/api/checks/C-NOT-FOUND", access=token), 404, 610)
    second = submit(token, "가" * 100)
    expect("title masked and pinned", call("PUT", f"/api/consultations/{sid}", {"title": "김가온님 상담", "pinned": True}, token))
    listed = expect("pinned first and default pagination", call("GET", "/api/consultations", access=token))
    assert listed["page"] == 0 and listed["size"] == 20 and listed["sessions"][0]["session_id"] == sid
    assert listed["sessions"][0]["pinned"] and "김가온" not in listed["sessions"][0]["title"]
    assert all(len(s["title"]) <= 40 for s in listed["sessions"])
    detail = expect("masked message history", call("GET", f"/api/consultations/{sid}", access=token))
    assert len(detail["messages"]) == 2 and all(m["sender"] == "USER" for m in detail["messages"])
    assert all("김가온" not in m["content"] for m in detail["messages"])
    expect("unpin", call("PUT", f"/api/consultations/{sid}", {"pinned": False}, token))
    assert expect("unpin read", call("GET", f"/api/consultations/{sid}", access=token))["pinned"] is False
    page = expect("pagination", call("GET", "/api/consultations?page=1&size=1", access=token))
    assert len(page["sessions"]) == 1
    for body in [{"title": ""}, {"title": "가" * 41}, {}]:
        expect("invalid title", call("PUT", f"/api/consultations/{sid}", body, token), 400, 601)
    expect("invalid pagination", call("GET", "/api/consultations?size=101", access=token), 400, 601)
    expect("SSE remains disabled", call("GET", "/api/checks/" + check + "/events", access=token), 403, 609)
    expect("consent off", call("PUT", "/api/users/me", {"save_history": False}, token))
    off = submit(token, "제 이름은 김가온입니다. 010-0000-0000", sid)
    assert off["session_id"] is None and off["message_id"] is None
    assert auth.db(f"SELECT COUNT(*) FROM CONSULT_MESSAGE WHERE SESSION_ID={sid};")[0] == "2"
    anonymous = submit(private, "제 이름은 김가온입니다. 010-0000-0000. 숨을 못 쉬어요")
    assert anonymous["session_id"] is None and anonymous["message_id"] is None and anonymous["emergency"]["level"] == "IMMEDIATE_119"
    assert auth.db(f"SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID={private_uid};")[0] == "0"
    assert auth.db(f"SELECT MESSAGE_ID IS NULL,QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID={auth.quote(anonymous['check_id'])};")[0] == "1\t1\t1"
    payload = auth.db(f"SELECT PAYLOAD FROM CHECK_TASK WHERE CHECK_ID={auth.quote(anonymous['check_id'])};")[0]
    assert "김가온" not in payload and "010-0000-0000" not in payload and "AI_NOT_CONNECTED" in payload
    expect("private check owner read", call("GET", "/api/checks/" + anonymous["check_id"], access=private))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: call("POST", "/api/consultations", {"question": "동시성 가상 질문"}, token), range(4)))
    concurrent_ids = [expect("concurrent check ID", response, 202, 202)["check_id"] for response in responses]
    assert len(set(concurrent_ids)) == 4
    rate_first = submit(rate)
    for _ in range(9): submit(rate, sid=rate_first["session_id"])
    rejected = call("POST", "/api/consultations", {"question": "숨을 못 쉬어요"}, rate)
    limited = expect("combined question rate limit", rejected, 429, 616)
    assert 1 <= int(rejected[2]["Retry-After"]) <= 60 and limited["emergency"]["level"] == "IMMEDIATE_119"
    other_check = submit(other)
    protected = other_check["check_id"]
    auth.db(f"UPDATE CHECK_REQUEST SET QUESTION_MASKED='SYNTHETIC_OTHER' WHERE CHECK_ID={auth.quote(protected)};")
    report = int(auth.db(f"INSERT INTO REPORT(CHECK_ID,USER_ID,REPORT_TYPE,CONTENT,STATUS,CREATED_AT) VALUES({auth.quote(check)},{other_uid},'FALSE_ALARM','SYNTHETIC_PRIVATE','PENDING',NOW()); SELECT LAST_INSERT_ID();")[-1])
    auth.db(f"INSERT INTO REPORT_REVIEW(REPORT_ID,DECISION,MEMO,REVIEWED_BY,REVIEWED_AT) VALUES({report},'REJECT','SYNTHETIC_PRIVATE',{other_uid},NOW());")
    auth.db(f"UPDATE CHECK_REQUEST SET QUESTION_MASKED='SYNTHETIC_PRIVATE',ANSWER_MASKED='SYNTHETIC_PRIVATE' WHERE CHECK_ID={auth.quote(check)}; UPDATE CHECK_TASK SET PAYLOAD=JSON_OBJECT('question','SYNTHETIC_PRIVATE') WHERE CHECK_ID={auth.quote(check)};")
    expect("delete one conversation", call("DELETE", f"/api/consultations/{sid}", access=token))
    assert auth.db(f"SELECT USER_ID IS NULL,MESSAGE_ID IS NULL,QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL FROM CHECK_REQUEST WHERE CHECK_ID={auth.quote(check)};")[0] == "1\t1\t1\t1"
    assert auth.db(f"SELECT CONTENT IS NULL FROM REPORT WHERE REPORT_ID={report}; SELECT MEMO IS NULL FROM REPORT_REVIEW WHERE REPORT_ID={report}; SELECT PAYLOAD IS NULL FROM CHECK_TASK WHERE CHECK_ID={auth.quote(check)};") == ["1", "1", "1"]
    assert auth.db(f"SELECT QUESTION_MASKED FROM CHECK_REQUEST WHERE CHECK_ID={auth.quote(protected)};")[0] == "SYNTHETIC_OTHER"
    expect("deleted session missing", call("GET", f"/api/consultations/{sid}", access=token), 404, 610)
    expect("deleted check identity detached", call("GET", "/api/checks/" + check, access=token), 403, 609)
    for query in ["", "?confirm=false"]:
        expect("delete all requires confirmation", call("DELETE", "/api/consultations" + query, access=token), 400, 601)
    deleted = expect("delete all confirmed", call("DELETE", "/api/consultations?confirm=true", access=token))
    assert deleted["deleted"] == 1
    assert len(expect("other user history intact", call("GET", "/api/consultations", access=other))["sessions"]) == 1
    assert expect("repeat delete all", call("DELETE", "/api/consultations?confirm=true", access=token))["deleted"] == 0
    expect("auth still works", call("GET", "/api/users/me", access=token))
    expect("withdrawal with conversation", call("DELETE", "/api/users/me", {"password": auth.PASSWORD}, rate))
    expect("withdrawn session rejected", call("GET", "/api/consultations", access=rate), 403, 617)
    expect("logout", call("DELETE", "/api/auth/tokens", access=private))
    expect("logged-out check blocked", call("GET", "/api/checks/" + anonymous["check_id"], access=private), 401, 607)
    checks = ",".join(auth.quote(v) for v in CHECKS)
    assert auth.db(f"SELECT COUNT(*) FROM CHECK_TASK WHERE CHECK_ID IN ({checks}) AND STATUS IN ('QUEUED','LEASED');")[0] == "0"
    assert auth.db(f"SELECT COUNT(*) FROM CONSULT_MESSAGE m JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID WHERE s.USER_ID IN ({uid},{other_uid},{private_uid}) AND SENDER<>'USER';")[0] == "0"
    health = call("GET", "/actuator/health")[1]
    assert health["status"] == "UP" and health["components"]["db"]["status"] == "UP"
    print("PASS no queued work, invented AI answers or model probabilities; health and DB UP", flush=True)
    print("EXAMPLE_ACCEPTED " + json.dumps({k: first[k] for k in ["result_code", "result_msg", "session_id",
          "message_id", "check_id", "status", "final_grade", "emergency", "inspection"]}, ensure_ascii=False), flush=True)
    print("EXAMPLE_EMERGENCY " + json.dumps(emergency["emergency"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    assert auth.db("SELECT COUNT(*) FROM USERS WHERE LOGIN_ID LIKE " + auth.quote(PREFIX + "%") + ";")[0] == "0"
    before = auth.table_checksums()
    schema = auth.db("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE(); SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE();")
    try:
        run()
    finally:
        own_cleanup()
        assert auth.table_checksums() == before, "Original table data changed; details suppressed"
        assert auth.db("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE(); SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE();") == schema == ["238", "40"]
        print("PASS synthetic fixtures removed; 24 original table checksums, 238 columns and 40 FKs preserved", flush=True)
    print(f"SUCCESS: {COUNT} HTTP assertions plus privacy, ownership, deletion and storage checks; no credentials printed.", flush=True)
