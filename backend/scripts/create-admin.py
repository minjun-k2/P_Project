#!/usr/bin/env python3
"""Operator-only bootstrap for the existing USERS/JWT contract. No public API added.

Ubuntu 24.04 / Python 3.12, Docker access, and the existing guardrail-db required.
Passwords are read with getpass, never argv, environment, SQL, files, or output.
"""
import argparse
import getpass
import hmac
import json
import re
import subprocess
import sys
import warnings
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo


class ProvisionError(Exception):
    pass


def hidden_password(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise ProvisionError('숨김 입력이 가능한 SSH 터미널에서 실행하세요. 평문 입력으로 대체하지 않습니다.') from None


def password_hash(password):
    # Matches AccountService.passwordRule(..., "ADMIN"), including BCrypt's byte limit.
    if (not 10 <= len(password) <= 72 or not all(33 <= ord(c) <= 126 for c in password)
            or not all(re.search(pattern, password) for pattern in [r'[A-Za-z]', r'[0-9]', r'[^A-Za-z0-9]'])):
        raise ProvisionError('관리자 비밀번호는 공백 없는 ASCII 10~72자, 영문·숫자·특수문자 3종이 필요합니다.')
    # Ubuntu 24.04's system BCrypt avoids installing a separate dependency.
    # crypt is removed in Python 3.13: abort rather than fall back to another algorithm.
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)
        try:
            import crypt
        except ImportError:
            raise ProvisionError('Ubuntu 24.04의 Python 3.12와 시스템 BCrypt가 필요합니다.') from None
    if crypt.METHOD_BLOWFISH not in crypt.methods:
        raise ProvisionError('시스템 BCrypt를 사용할 수 없습니다.')
    encoded = crypt.crypt(password, crypt.mksalt(crypt.METHOD_BLOWFISH, rounds=1024))
    if (not isinstance(encoded, str) or not re.fullmatch(r'\$2[aby]\$10\$[./A-Za-z0-9]{53}', encoded)
            or not hmac.compare_digest(crypt.crypt(password, encoded), encoded)):
        raise ProvisionError('BCrypt 생성 검증에 실패했습니다.')
    return encoded


def db_sql(statement, container='guardrail-db', database='guardrail'):
    if (not re.fullmatch(r'guardrail-db(?:-[A-Za-z0-9_.-]+)?', container)
            or not re.fullmatch(r'guardrail(?:_worker_it_[a-z0-9]+)?', database)):
        raise ProvisionError('GuardRail 전용 DB 대상만 허용합니다.')
    result = subprocess.run(['docker', 'exec', '-i', container, 'sh', '-c',
        'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb --user=root --default-character-set=utf8mb4 '
        '--batch --raw --skip-column-names "$1"', 'sh', database],
        input=statement, text=True, capture_output=True)
    if result.returncode:
        error = re.search(r'ERROR (\d+)', result.stderr)
        code = error.group(1) if error else 'unknown'
        raise ProvisionError('DB 작업 실패 (코드 '+code+'): SQL과 상세 오류는 표시하지 않습니다.')
    return result.stdout.strip()


def literal(value):
    return 'CONVERT(0x' + value.encode('utf-8').hex() + ' USING utf8mb4) COLLATE utf8mb4_unicode_ci'


def create_admin(login_id, password, nickname, *, container='guardrail-db', database='guardrail'):
    if not re.fullmatch(r'[A-Za-z0-9]{4,20}', login_id) or not 2 <= len(nickname) <= 12 or not nickname.strip():
        raise ProvisionError('아이디는 영문·숫자 4~20자, 닉네임은 2~12자여야 합니다.')
    encoded = password_hash(password)
    at = datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y-%m-%d %H:%M:%S')
    # One connection/advisory lock: concurrent first-admin attempts cannot create two accounts.
    # No existing account is ever promoted, updated, deleted, or reset.
    inserted = db_sql(f"""
        SET @admin_lock=GET_LOCK(CONCAT(DATABASE(),':first-admin'),10);
        START TRANSACTION;
        INSERT INTO USERS(LOGIN_ID,PASSWORD_HASH,NICKNAME,ROLE,TERMS_AGREED_AT,PRIVACY_AGREED,
            AGREED_AT,STATUS,LOGIN_FAIL_COUNT,CREATED_AT,UPDATED_AT)
        SELECT {literal(login_id)},{literal(encoded)},{literal(nickname)},'ADMIN','{at}','N',
            '{at}','ACTIVE',0,'{at}','{at}'
        WHERE @admin_lock=1 AND NOT EXISTS(SELECT 1 FROM USERS WHERE ROLE='ADMIN')
            AND NOT EXISTS(SELECT 1 FROM USERS WHERE LOGIN_ID={literal(login_id)});
        SELECT ROW_COUNT();
        COMMIT;
        DO RELEASE_LOCK(CONCAT(DATABASE(),':first-admin'));
        """, container, database)
    if inserted != '1':
        raise ProvisionError('관리자 또는 동일 아이디가 이미 있거나 잠금을 얻지 못했습니다. 기존 계정은 변경하지 않았습니다.')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify_admin(api_base_url, login_id, password):
    url = urlsplit(api_base_url)
    if (url.username or url.password or url.query or url.fragment or url.path not in ['', '/']
            or not url.hostname or not (url.scheme == 'https'
                or url.scheme == 'http' and url.hostname in ['127.0.0.1', 'localhost', '::1'])):
        raise ProvisionError('API는 로컬 SSH 터널 주소 또는 정상 HTTPS 주소만 허용합니다.')
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(method, path, body=None, token=None):
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        req = Request(api_base_url.rstrip('/') + path, method=method, headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
        try:
            with opener.open(req, timeout=10) as response:
                return response.status, json.loads(response.read(65536))
        except HTTPError as error:
            return error.code, None
        except (URLError, TimeoutError, ValueError):
            raise ProvisionError('API 연결/응답 검증 실패. 주소와 서버 상태를 확인하세요.') from None

    access = None
    try:
        status, body = request('POST', '/api/auth/tokens', dict(login_id=login_id, password=password))
        if status != 200 or not isinstance(body, dict):
            raise ProvisionError('관리자 로그인 실패. 상세 응답과 인증정보는 표시하지 않습니다.')
        access = body.get('access_token')
        if body.get('role') != 'ADMIN' or not isinstance(access, str) or not access:
            raise ProvisionError('ADMIN 로그인 응답을 확인하지 못했습니다.')
        for path in ['/api/admin/dashboard', '/api/admin/workers', '/api/admin/model-versions?model=M1', '/api/admin/evidence-documents']:
            status, response = request('GET', path, token=access)
            if status != 200 or not isinstance(response, dict) or response.get('result_code') != 200:
                raise ProvisionError('관리자 읽기 API 접근 검증에 실패했습니다.')
    finally:
        if access:
            status, _ = request('DELETE', '/api/auth/tokens', token=access)
            if status != 200:
                raise ProvisionError('검증 세션 로그아웃 실패. 서버 상태를 확인하세요.')
    if request('GET', '/api/admin/dashboard', token=access)[0] != 401:
        raise ProvisionError('로그아웃 후 토큰 폐기를 확인하지 못했습니다.')


def main():
    parser = argparse.ArgumentParser(description='운영자 전용 최초 관리자 생성 및 실제 로그인 검증')
    parser.add_argument('--verify-only', action='store_true', help='계정을 생성하지 않고 기존 관리자 로그인만 검증')
    parser.add_argument('--db-container', default='guardrail-db')
    parser.add_argument('--database', default='guardrail')
    parser.add_argument('--api-base-url', default='http://127.0.0.1:38080')
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise ProvisionError('MobaXterm/SSH의 대화형 터미널에서 실행하세요. 비밀번호 파이프 입력은 허용하지 않습니다.')
    if not args.verify_only:
        count = db_sql("SELECT COUNT(*) FROM USERS WHERE ROLE='ADMIN'", args.db_container, args.database)
        if count != '0':
            raise ProvisionError('기존 관리자가 있습니다. 자동 추가/변경하지 않습니다. 확인은 --verify-only를 사용하세요.')
    login_id = input('관리자 아이디 (영문·숫자 4~20자): ').strip()
    nickname = None
    if not args.verify_only:
        nickname = input('관리자 닉네임 (2~12자, 기본 관리자): ').strip() or '관리자'
        print('프로젝트의 실제 필수 동의 4개(약관·민감정보·외부 AI·진단 대체 아님)를 먼저 확인하세요.')
        if input('본인이 실제 안내를 확인하고 동의했습니까? [yes/NO]: ').strip() != 'yes':
            raise ProvisionError('동의 확인 없이 계정을 생성하지 않습니다.')
    password = hidden_password('관리자 비밀번호 (표시되지 않음): ')
    if not args.verify_only:
        if not hmac.compare_digest(password.encode('utf-8'), hidden_password('관리자 비밀번호 확인: ').encode('utf-8')):
            raise ProvisionError('비밀번호가 일치하지 않습니다.')
        create_admin(login_id, password, nickname, container=args.db_container, database=args.database)
        print('신규 ADMIN 계정 생성 완료. 기록 저장 동의 N. 기존 계정은 변경하지 않았습니다.')
    verify_admin(args.api_base_url, login_id, password)
    print('관리자 로그인·읽기 API 4개·로그아웃·토큰 폐기 검증 PASS. 비밀값은 저장하거나 출력하지 않았습니다.')


if __name__ == '__main__':
    try:
        main()
    except ProvisionError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print('입력 취소. 비밀값은 출력하지 않습니다.', file=sys.stderr)
        sys.exit(1)
    except Exception:
        print('실행 실패. 비밀정보 보호를 위해 상세 오류는 표시하지 않습니다.', file=sys.stderr)
        sys.exit(1)
