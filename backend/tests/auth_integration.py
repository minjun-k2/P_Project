#!/usr/bin/env python3
"""Real-container auth checks. Uses only random, scoped fixtures; never prints credentials.

Run from the Ubuntu host: python3 -B backend/tests/auth_integration.py
Requires a healthy backend, docker access, and the private root .env for expiry tests.
All fixture rows are removed in finally; existing table checksums must remain unchanged.
"""

import base64
import concurrent.futures
import datetime as dt
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:38080"
PREFIX = "it" + secrets.token_hex(4)
CHECK_IDS = ["C-" + PREFIX + suffix for suffix in ("a", "b", "c")]
PASSWORD = "T" + secrets.token_hex(5) + "!7"
NEXT_PASSWORD = "N" + secrets.token_hex(5) + "!8"
AGREEMENTS = dict(terms=True, sensitive_info=True, external_ai=True, not_diagnosis=True)
USER_IDS = set()
SESSION_IDS = []
REPORT_IDS = []
COUNT = 0


def db(statement):
    command = ["docker", "exec", "-i", "guardrail-db", "sh", "-c",
               'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb --default-character-set=utf8mb4 '
               '--user="$MARIADB_USER" --batch --raw --skip-column-names guardrail']
    result = subprocess.run(command, input=statement, text=True, capture_output=True)
    if result.returncode:
        raise AssertionError("Database fixture operation failed; SQL details suppressed")
    return result.stdout.strip().splitlines()


def quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def call(method, path, body=None, access=None):
    headers = {"Content-Type": "application/json"}
    if access:
        headers["Authorization"] = "Bearer " + access
    request = urllib.request.Request(BASE + path, method=method, headers=headers,
                                    data=json.dumps(body).encode() if body is not None else None)
    try:
        response = urllib.request.urlopen(request, timeout=20)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        result = json.load(response)
        if method == "POST" and path == "/api/users" and response.status == 201:
            USER_IDS.add(int(result["user_id"]))
        return response.status, result


def check(label, response, status, code):
    global COUNT
    actual_status, result = response
    assert actual_status == status and result.get("result_code") == code, (
        label + ": unexpected HTTP/result_code (sensitive response suppressed)")
    assert isinstance(result.get("result_msg"), str), label + ": missing result_msg"
    if status >= 400:
        assert set(result) == {"result_code", "result_msg"}, label + ": error details exposed"
    COUNT += 1
    print("PASS " + label, flush=True)
    return result


def signup(name, **overrides):
    body = dict(login_id=name, password=PASSWORD, agreements=AGREEMENTS)
    body.update(overrides)
    return call("POST", "/api/users", body)


def login(name, password=PASSWORD):
    return check("login", call("POST", "/api/auth/tokens", dict(login_id=name, password=password)), 200, 200)


def claims(token):
    value = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))


def signed(claim_values, algorithm="HS256"):
    secret = None
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("JWT_SECRET="):
            secret = base64.b64decode(line.split("=", 1)[1].strip().strip("\"'"))
    assert secret is not None, "Private JWT key unavailable for expiry verification"
    encode = lambda obj: base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=")
    data = encode(dict(alg=algorithm, typ="JWT")) + b"." + encode(claim_values)
    signature = hmac.new(secret, data, hashlib.sha512 if algorithm == "HS512" else hashlib.sha256).digest()
    return (data + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode()


def table_checksums():
    names = db("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME;")
    assert len(names) == 24, "Expected the original 24 tables"
    return db("CHECKSUM TABLE " + ",".join("`" + n + "`" for n in names) + " EXTENDED;")


def cleanup():
    # Every statement is limited to this run's unpredictable IDs/prefix.
    ids = db("SELECT USER_ID FROM USERS WHERE LOGIN_ID LIKE " + quote(PREFIX + "%") + ";")
    own = ",".join(str(int(value)) for value in ids) or "-1"
    checks = ",".join(quote(value) for value in CHECK_IDS)
    reports = ",".join(str(value) for value in REPORT_IDS) or "-1"
    db(f"""START TRANSACTION;
        DELETE FROM REPORT_REVIEW WHERE REPORT_ID IN ({reports});
        DELETE FROM REPORT WHERE REPORT_ID IN ({reports});
        DELETE FROM CHECK_TASK WHERE CHECK_ID IN ({checks});
        DELETE FROM CHECK_REQUEST WHERE CHECK_ID IN ({checks});
        DELETE m FROM CONSULT_MESSAGE m JOIN CONSULT_SESSION s ON s.SESSION_ID=m.SESSION_ID WHERE s.USER_ID IN ({own});
        DELETE FROM CONSULT_SESSION WHERE USER_ID IN ({own});
        DELETE FROM USERS WHERE USER_ID IN ({own});
        COMMIT;""")


def run():
    global COUNT
    name = PREFIX + "a"
    other_name = PREFIX + "b"
    check("availability", call("GET", "/api/users/login-id-availability?login_id=" + name), 200, 200)
    check("invalid login id", call("GET", "/api/users/login-id-availability?login_id=x"), 400, 601)
    check("missing agreements", signup(PREFIX + "c", agreements=None), 400, 604)
    check("false agreement", signup(PREFIX + "d", agreements=dict(AGREEMENTS, external_ai=False)), 400, 604)
    check("password policy", signup(PREFIX + "e", password="x" * 10), 400, 603)
    check("nickname policy", signup(PREFIX + "f", nickname="x"), 400, 601)
    check("role injection rejected", signup(PREFIX + "g", role="ADMIN"), 400, 601)
    check("camelCase fields rejected", call("POST", "/api/users", dict(loginId=PREFIX + "h", password=PASSWORD, agreements=AGREEMENTS)), 400, 601)
    created = check("signup 201", signup(name), 201, 201)
    uid = int(created["user_id"])
    assert created["result_msg"] == "가입 완료"
    check("duplicate id", signup(name), 409, 602)
    check("case-insensitive duplicate id", signup(name.upper()), 409, 602)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: signup(other_name), range(2)))
    assert sorted((s, b["result_code"]) for s, b in responses) == [(201, 201), (409, 602)]
    print("PASS concurrent signup UNIQUE constraint", flush=True)
    other_uid = int(next(b["user_id"] for s, b in responses if s == 201))
    stored = db(f"SELECT PASSWORD_HASH,ROLE,PRIVACY_AGREED,NICKNAME,TERMS_AGREED_AT IS NOT NULL FROM USERS WHERE USER_ID={uid};")[0].split("\t")
    assert stored[0].startswith(("$2a$", "$2b$")) and len(stored[0]) == 60 and stored[0] != PASSWORD
    assert stored[1:] == ["USER", "N", name, "1"]
    print("PASS BCrypt storage, USER-only role, default nickname/consent and agreement timestamp", flush=True)
    check("unknown login", call("POST", "/api/auth/tokens", dict(login_id=PREFIX + "z", password=PASSWORD)), 401, 605)
    first = login(name)
    access, refresh = first["access_token"], first["refresh_token"]
    assert claims(access)["exp"] - claims(access)["iat"] == 1800
    assert claims(refresh)["exp"] - claims(refresh)["iat"] == 14 * 86400
    assert db(f"SELECT REFRESH_TOKEN_HASH FROM USERS WHERE USER_ID={uid};")[0] == hashlib.sha256(refresh.encode()).hexdigest()
    me = check("JWT me", call("GET", "/api/users/me", access=access), 200, 200)
    assert me["created_at"].endswith("+09:00") and me["save_history"] is False
    check("missing token", call("GET", "/api/users/me"), 401, 607)
    check("forged token", call("GET", "/api/users/me", access=access[:-12] + "forgedvalueX"), 401, 607)
    old = claims(access)
    old.update(iat=int(time.time()) - 3600, exp=int(time.time()) - 1)
    check("signed expired access", call("GET", "/api/users/me", access=signed(old)), 401, 607)
    no_exp = claims(access)
    del no_exp["exp"]
    check("missing expiry", call("GET", "/api/users/me", access=signed(no_exp)), 401, 607)
    check("algorithm substitution", call("GET", "/api/users/me", access=signed(claims(access), "HS512")), 401, 607)
    check("refresh cannot act as access", call("GET", "/api/users/me", access=refresh), 401, 607)
    check("access cannot act as refresh", call("PUT", "/api/auth/tokens", dict(refresh_token=access)), 401, 607)
    expired_refresh = claims(refresh)
    expired_refresh.update(iat=int(time.time()) - 15 * 86400, exp=int(time.time()) - 1)
    expired_raw = signed(expired_refresh)
    # Match the DB hash so the test isolates JWT expiry, rather than hash mismatch.
    db(f"UPDATE USERS SET REFRESH_TOKEN_HASH={quote(hashlib.sha256(expired_raw.encode()).hexdigest())} WHERE USER_ID={uid};")
    expired_result = call("PUT", "/api/auth/tokens", dict(refresh_token=expired_raw))
    db(f"UPDATE USERS SET REFRESH_TOKEN_HASH={quote(hashlib.sha256(refresh.encode()).hexdigest())} WHERE USER_ID={uid};")
    check("signed expired refresh", expired_result, 401, 607)
    check("admin denied for USER", call("GET", "/api/admin/dashboard", access=access), 403, 609)
    check("company denied for USER", call("GET", "/api/company/usage", access=access), 403, 609)
    check("worker auth stays disabled", call("GET", "/internal/check-tasks/next", access=access), 403, 609)
    check("API key auth stays disabled", call("POST", "/v1/checks", {}, access), 403, 609)
    second = login(name)
    check("relogin revokes old access", call("GET", "/api/users/me", access=access), 401, 607)
    check("relogin revokes old refresh", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 401, 607)
    access, refresh = second["access_token"], second["refresh_token"]
    pair = check("refresh rotates pair", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 200, 200)
    check("rotation revokes previous access", call("GET", "/api/users/me", access=access), 401, 607)
    check("old refresh replay denied", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 401, 607)
    barrier = threading.Barrier(2)
    def refresh_race(_):
        barrier.wait()
        return call("PUT", "/api/auth/tokens", dict(refresh_token=pair["refresh_token"]))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(refresh_race, range(2)))
    assert sorted((s, b["result_code"]) for s, b in results) == [(200, 200), (401, 607)]
    winner = next(b for s, b in results if s == 200)
    access, refresh = winner["access_token"], winner["refresh_token"]
    check("concurrent refresh winner usable", call("GET", "/api/users/me", access=access), 200, 200)
    # 605 must commit, not roll back the counter. The fifth failure locks for ten minutes.
    for attempt in range(1, 6):
        check("login failure " + str(attempt), call("POST", "/api/auth/tokens", dict(login_id=name, password=NEXT_PASSWORD)),
              423 if attempt == 5 else 401, 606 if attempt == 5 else 605)
        assert int(db(f"SELECT LOGIN_FAIL_COUNT FROM USERS WHERE USER_ID={uid};")[0]) == attempt
    lock = db(f"SELECT STATUS,LOCKED_UNTIL,REFRESH_TOKEN_HASH IS NULL FROM USERS WHERE USER_ID={uid};")[0].split("\t")
    remaining = dt.datetime.fromisoformat(lock[1]) - dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).replace(tzinfo=None)
    assert lock[0] == "LOCKED" and lock[2] == "1" and 540 < remaining.total_seconds() <= 600
    check("locked correct password", call("POST", "/api/auth/tokens", dict(login_id=name, password=PASSWORD)), 423, 606)
    before = (dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) - dt.timedelta(seconds=2)).strftime("%Y-%m-%d %H:%M:%S")
    db(f"UPDATE USERS SET LOCKED_UNTIL={quote(before)} WHERE USER_ID={uid};")
    active = login(name)
    access, refresh = active["access_token"], active["refresh_token"]
    assert db(f"SELECT LOGIN_FAIL_COUNT,STATUS,LAST_LOGIN_AT IS NOT NULL FROM USERS WHERE USER_ID={uid};")[0] == "0\tACTIVE\t1"
    print("PASS lock expiry, failure reset and last-login timestamp", flush=True)
    db(f"UPDATE USERS SET STATUS='SUSPENDED' WHERE USER_ID={uid};")
    check("suspended login", call("POST", "/api/auth/tokens", dict(login_id=name, password=PASSWORD)), 403, 617)
    check("suspended access", call("GET", "/api/users/me", access=access), 403, 617)
    db(f"UPDATE USERS SET STATUS='ACTIVE' WHERE USER_ID={uid};")
    # Privacy fixtures contain markers only; no medical result/model output is fabricated.
    sid = int(db(f"INSERT INTO CONSULT_SESSION(USER_ID,TITLE,PINNED,CREATED_AT,UPDATED_AT) VALUES({uid},'AUTH_TEST_ONLY','N',NOW(),NOW()); SELECT LAST_INSERT_ID();")[-1])
    SESSION_IDS.append(sid)
    mid = int(db(f"INSERT INTO CONSULT_MESSAGE(SESSION_ID,SENDER,CONTENT_MASKED,CREATED_AT) VALUES({sid},'USER','AUTH_TEST_PRIVATE',NOW()); SELECT LAST_INSERT_ID();")[-1])
    for index, check_id in enumerate(CHECK_IDS):
        owner = str(uid) if index == 0 else ("NULL" if index == 1 else str(other_uid))
        message = str(mid) if index < 2 else "NULL"
        db(f"INSERT INTO CHECK_REQUEST(CHECK_ID,SOURCE_TYPE,USER_ID,MESSAGE_ID,QUESTION_MASKED,ANSWER_MASKED,STATUS,FINAL_GRADE,REQUESTED_AT) VALUES({quote(check_id)},'CHAT',{owner},{message},'AUTH_TEST_PRIVATE','AUTH_TEST_PRIVATE','QUEUED','PENDING',NOW());")
    db(f"INSERT INTO CHECK_TASK(CHECK_ID,TASK_TYPE,STATUS,PAYLOAD,ATTEMPTS,CREATED_AT) VALUES({quote(CHECK_IDS[0])},'TRIAGE','LEASED',JSON_OBJECT('question','AUTH_TEST_PRIVATE'),1,NOW());")
    report = int(db(f"INSERT INTO REPORT(CHECK_ID,USER_ID,REPORT_TYPE,CONTENT,STATUS,CREATED_AT) VALUES({quote(CHECK_IDS[0])},{uid},'FALSE_ALARM','AUTH_TEST_PRIVATE','PENDING',NOW()); SELECT LAST_INSERT_ID();")[-1])
    REPORT_IDS.append(report)
    db(f"INSERT INTO REPORT_REVIEW(REPORT_ID,DECISION,MEMO,REVIEWED_BY,REVIEWED_AT) VALUES({report},'REJECT','AUTH_TEST_PRIVATE',{other_uid},NOW());")
    db(f"UPDATE USERS SET PRIVACY_AGREED='Y',AGREED_AT='2020-01-01 00:00:00' WHERE USER_ID={uid};")
    check("profile update", call("PUT", "/api/users/me", dict(nickname="검증계정", save_history=False), access), 200, 200)
    profile = check("updated profile", call("GET", "/api/users/me", access=access), 200, 200)
    assert profile["nickname"] == "검증계정" and profile["save_history"] is False
    assert db(f"SELECT PRIVACY_AGREED,AGREED_AT>'2020-01-01', (SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID={uid}) FROM USERS WHERE USER_ID={uid};")[0] == "N\t1\t1"
    check("wrong current password", call("PUT", "/api/users/me/password", dict(current_password=NEXT_PASSWORD, new_password=PASSWORD), access), 400, 608)
    check("weak new password", call("PUT", "/api/users/me/password", dict(current_password=PASSWORD, new_password="x" * 10), access), 400, 603)
    changed = check("password change", call("PUT", "/api/users/me/password", dict(current_password=PASSWORD, new_password=NEXT_PASSWORD), access), 200, 200)
    assert changed["result_msg"] == "다시 로그인해 주세요"
    check("password change revokes access", call("GET", "/api/users/me", access=access), 401, 607)
    check("password change revokes refresh", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 401, 607)
    fresh = login(name, NEXT_PASSWORD)
    access, refresh = fresh["access_token"], fresh["refresh_token"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        logins = list(pool.map(lambda _: call("POST", "/api/auth/tokens", dict(login_id=name, password=NEXT_PASSWORD)), range(2)))
    assert all(status == 200 for status, _ in logins)
    checks = [(tokens, call("GET", "/api/users/me", access=tokens["access_token"])[0]) for _, tokens in logins]
    assert sorted(status for _, status in checks) == [200, 401]
    latest = next(tokens for tokens, status in checks if status == 200)
    access, refresh = latest["access_token"], latest["refresh_token"]
    print("PASS concurrent login leaves exactly one active device", flush=True)
    check("logout", call("DELETE", "/api/auth/tokens", access=access), 200, 200)
    check("logout revokes access", call("GET", "/api/users/me", access=access), 401, 607)
    check("logout revokes refresh", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 401, 607)
    fresh = login(name, NEXT_PASSWORD)
    access, refresh = fresh["access_token"], fresh["refresh_token"]
    check("withdrawal current password", call("DELETE", "/api/users/me", dict(password=PASSWORD), access), 400, 608)
    assert db(f"SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID={uid};")[0] == "1"
    removed = check("withdrawal", call("DELETE", "/api/users/me", dict(password=NEXT_PASSWORD), access), 200, 200)
    assert removed["result_msg"] == "탈퇴 완료"
    assert db(f"SELECT STATUS,NICKNAME,PRIVACY_AGREED,REFRESH_TOKEN_HASH IS NULL,LAST_LOGIN_AT IS NULL FROM USERS WHERE USER_ID={uid};")[0] == "WITHDRAWN\t탈퇴회원\tN\t1\t1"
    assert db(f"SELECT COUNT(*) FROM CONSULT_SESSION WHERE USER_ID={uid};")[0] == "0"
    assert db(f"SELECT COUNT(*) FROM CONSULT_MESSAGE WHERE SESSION_ID={sid};")[0] == "0"
    for check_id in CHECK_IDS[:2]:
        assert db(f"SELECT USER_ID IS NULL,MESSAGE_ID IS NULL,QUESTION_MASKED IS NULL,ANSWER_MASKED IS NULL,STATUS FROM CHECK_REQUEST WHERE CHECK_ID={quote(check_id)};")[0] == "1\t1\t1\t1\tFAILED"
    assert db(f"SELECT USER_ID,QUESTION_MASKED FROM CHECK_REQUEST WHERE CHECK_ID={quote(CHECK_IDS[2])};")[0] == str(other_uid) + "\tAUTH_TEST_PRIVATE"
    assert db(f"SELECT PAYLOAD IS NULL,STATUS FROM CHECK_TASK WHERE CHECK_ID={quote(CHECK_IDS[0])};")[0] == "1\tFAILED"
    assert db(f"SELECT USER_ID IS NULL,CONTENT IS NULL FROM REPORT WHERE REPORT_ID={report};")[0] == "1\t1"
    assert db(f"SELECT MEMO IS NULL FROM REPORT_REVIEW WHERE REPORT_ID={report};")[0] == "1"
    print("PASS withdrawal FK cleanup, orphan-message references, payload and free-text anonymization", flush=True)
    check("withdrawn login", call("POST", "/api/auth/tokens", dict(login_id=name, password=NEXT_PASSWORD)), 403, 617)
    check("withdrawn access", call("GET", "/api/users/me", access=access), 403, 617)
    check("withdrawn refresh", call("PUT", "/api/auth/tokens", dict(refresh_token=refresh)), 403, 617)
    check("withdrawn login id reserved", signup(name), 409, 602)
    assert check("withdrawn id unavailable", call("GET", "/api/users/login-id-availability?login_id=" + name), 200, 200)["available"] is False
    # Privileged accounts are temporary test fixtures, never default operational accounts.
    for role in ("COMPANY", "REVIEWER", "ADMIN"):
        db(f"UPDATE USERS SET ROLE={quote(role)} WHERE USER_ID={other_uid};")
        privileged = login(other_name)
        assert privileged["role"] == role
        check(role + " withdrawal policy blocked", call("DELETE", "/api/users/me", dict(password=PASSWORD), privileged["access_token"]), 403, 609)
    admin_access = privileged["access_token"]
    check("admin minimum length", call("PUT", "/api/users/me/password", dict(current_password=PASSWORD, new_password="Aa1!aaaaa"), admin_access), 400, 603)
    check("admin three classes", call("PUT", "/api/users/me/password", dict(current_password=PASSWORD, new_password="Abcdef12345"), admin_access), 400, 603)
    check("admin password policy", call("PUT", "/api/users/me/password", dict(current_password=PASSWORD, new_password=NEXT_PASSWORD), admin_access), 200, 200)
    assert call("GET", "/actuator/health")[1]["components"]["db"]["status"] == "UP"
    print("PASS Actuator and DB remain UP", flush=True)


if __name__ == "__main__":
    assert db("SELECT COUNT(*) FROM USERS WHERE LOGIN_ID LIKE " + quote(PREFIX + "%") + ";")[0] == "0"
    before_checksums = table_checksums()
    before_schema = db("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE(); SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE();")
    try:
        run()
    finally:
        cleanup()
        assert table_checksums() == before_checksums, "Existing table data checksum changed"
        assert db("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE(); SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE();") == before_schema == ["238", "40"]
        print("PASS fixtures removed; all 24 original table data checksums, 238 columns and 40 FKs preserved", flush=True)
    print(f"SUCCESS: {COUNT} HTTP assertions plus concurrency, storage and privacy checks; no credentials printed.", flush=True)
