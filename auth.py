"""학교 이메일 인증 회원가입 · 로그인 API.

흐름: ① api/email/send-code  학교 메일 주소 검사 → 6자리 인증번호를 Brevo API 로 발송
      ② api/email/verify     인증번호 확인 → 15분짜리 1회용 signup_token 발급
      ③ api/signup           signup_token + 아이디/닉네임/비밀번호 → 서버가 Supabase users 에 저장 (비밀번호는 scrypt 해시)
      ④ api/login            서버가 비밀번호 해시를 비교 (예전 평문 비밀번호는 로그인 성공 시 해시로 바꿔 저장)

환경변수 — Find-App/.env 에 두고 `set -a; source .env; set +a` 후 uvicorn 을 띄운다 (.env 는 git 에 안 올라감):
    BREVO_API_KEY         Brevo › SMTP & API › API Keys 에서 발급
    BREVO_SENDER_EMAIL    Brevo › Senders 에 등록·인증한 보내는 주소
                          (내 도메인이 없으면 Brevo 가 실제 발신 주소를 ...@brevosend.com 으로 바꿔 보낸다)
    SUPABASE_URL          https://xxxx.supabase.co
    SUPABASE_SERVICE_KEY  Project Settings › API 의 service_role(또는 secret) 키 — 서버 전용, 브라우저에 절대 넣지 말 것
    [SCHOOL_DOMAIN=suwon.ac.kr]  [EMAIL_DAILY_CAP=250]
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(prefix="/api")

SCHOOL_DOMAIN = os.environ.get("SCHOOL_DOMAIN", "suwon.ac.kr").strip().lower()
# '+' 별칭(a+1@...)은 받지 않는다 — 메일함 하나로 계정을 여러 개 만드는 것을 막기 위해
EMAIL_RE = re.compile(r"^[a-z0-9._-]{1,64}@" + re.escape(SCHOOL_DOMAIN) + r"$")
ID_RE = re.compile(r"^[A-Za-z0-9_]{4,20}$")
CODE_TTL = 300          # 인증번호 유효시간(초)
RESEND_GAP = 60         # 같은 주소로 재발송 간격(초)
MAX_TRIES = 5           # 인증번호 하나당 입력 기회
PER_EMAIL_DAY = 5       # 같은 주소로 하루 최대 발송 수
TOKEN_TTL = 900         # 인증 후 가입을 마쳐야 하는 시간(초)
DAILY_CAP = int(os.environ.get("EMAIL_DAILY_CAP", "250"))  # Brevo 무료 하루 300통보다 낮게
REQUIRED_ENV = ("BREVO_API_KEY", "BREVO_SENDER_EMAIL", "SUPABASE_URL", "SUPABASE_SERVICE_KEY")

_lock = threading.Lock()
_codes = {}                     # email -> {mac, exp, tries, sent}
_tokens = {}                    # signup_token -> (email, exp)
_sent = defaultdict(deque)      # email -> 최근 24시간 발송 시각
_hits = defaultdict(deque)      # 제한 키 -> 최근 요청 시각
_daily = {"day": "", "n": 0}
_MAC_KEY = secrets.token_bytes(32)  # 인증번호를 메모리에 그대로 두지 않기 위한 서버 비밀값 (재시작하면 바뀜)


# ── 공통 ──────────────────────────────────────────────────────────────
def client_ip(request: Request) -> str:
    """공개 주소의 프록시가 덮어쓰는 X-Real-IP 를 쓴다.
    X-Forwarded-For 의 첫 값은 접속자가 마음대로 넣을 수 있어서 호출 제한을 우회당한다."""
    return (request.headers.get("x-real-ip") or "").strip() or request.client.host


def limit(key: str, n: int, window: int, msg="요청이 너무 많아요. 잠시 후 다시 시도해주세요"):
    now = time.time()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= n:
            raise HTTPException(429, msg)
        q.append(now)


def configured() -> bool:
    return all(os.environ.get(k) for k in REQUIRED_ENV)


def need_config():
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        print("[auth] 환경변수 없음:", ", ".join(missing), flush=True)
        raise HTTPException(503, "서버에 회원가입 설정이 아직 안 되어 있어요")


def norm_email(s: str) -> str:
    return (s or "").strip().lower()


def code_mac(email: str, code: str) -> bytes:
    return hmac.new(_MAC_KEY, f"{email}:{code}".encode(), hashlib.sha256).digest()


def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw: str, stored: str) -> bool:
    if stored.startswith("scrypt$"):
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    return hmac.compare_digest(pw.encode(), stored.encode())  # 예전에 평문으로 저장된 계정


_DUMMY_HASH = hash_pw(secrets.token_hex(8))  # 없는 아이디도 같은 시간이 걸리게 (아이디 존재 여부 추측 방지)


# ── 외부 서비스 ───────────────────────────────────────────────────────
def supabase(method: str, path: str, body=None, prefer=None):
    """Supabase REST 호출. (상태코드, JSON) 을 돌려준다."""
    key = os.environ["SUPABASE_SERVICE_KEY"]
    h = {"apikey": key, "Content-Type": "application/json"}
    if key.startswith("eyJ"):  # 예전 JWT 형식 키만 Authorization 에 넣는다 (새 sb_secret_ 키는 apikey 만)
        h["Authorization"] = f"Bearer {key}"
    if prefer:
        h["Prefer"] = prefer
    req = urllib.request.Request(os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + path,
                                 data=None if body is None else json.dumps(body).encode(), headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        print(f"[auth] Supabase {method} {path.split('?')[0]} -> {e.code} {e.read()[:300]!r}", flush=True)
        return e.code, None
    except Exception as e:
        print(f"[auth] Supabase 연결 실패: {e!r}", flush=True)
        return 0, None


def user_exists(col: str, val: str) -> bool:
    st, rows = supabase("GET", f"users?select=id&{col}=eq.{urllib.parse.quote(val, safe='')}&limit=1")
    if st != 200:
        raise HTTPException(502, "회원 정보를 확인하지 못했어요. 잠시 후 다시 시도해주세요")
    return bool(rows)


def send_code_mail(to: str, code: str):
    body = {
        "sender": {"name": "찾았대", "email": os.environ["BREVO_SENDER_EMAIL"]},
        "to": [{"email": to}],
        "subject": "[찾았대] 회원가입 인증번호",
        "textContent": f"찾았대 회원가입 인증번호: {code}\n\n5분 안에 입력해주세요.\n"
                       "본인이 요청하지 않았다면 이 메일은 무시하셔도 됩니다.",
        "htmlContent": "<div style='font-family:sans-serif;font-size:15px;line-height:1.6'>"
                       "<p>찾았대 회원가입 인증번호입니다.</p>"
                       f"<p style='font-size:28px;font-weight:700;letter-spacing:6px'>{code}</p>"
                       "<p>5분 안에 입력해주세요.<br>본인이 요청하지 않았다면 이 메일은 무시하셔도 됩니다.</p></div>",
    }
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(body).encode(), method="POST",
                                 headers={"api-key": os.environ["BREVO_API_KEY"], "Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
    except urllib.error.HTTPError as e:  # 인증번호는 로그에 남기지 않는다
        print(f"[auth] Brevo 발송 실패 {e.code}: {e.read()[:300]!r}", flush=True)
        raise
    except Exception as e:
        print(f"[auth] Brevo 연결 실패: {e!r}", flush=True)
        raise


# ── API ───────────────────────────────────────────────────────────────
class EmailIn(BaseModel):
    email: str


class VerifyIn(BaseModel):
    email: str
    code: str


class SignupIn(BaseModel):
    signup_token: str
    student_id: str
    nickname: str
    password: str


class LoginIn(BaseModel):
    student_id: str
    password: str


@router.post("/email/send-code")
def send_code(body: EmailIn, request: Request):
    need_config()
    email = norm_email(body.email)
    if not EMAIL_RE.match(email):
        raise HTTPException(400, f"학교 이메일(@{SCHOOL_DOMAIN})만 가입할 수 있어요")
    limit("send:" + client_ip(request), 10, 3600)
    if user_exists("email", email):
        raise HTTPException(409, "이미 가입된 이메일이에요")
    now = time.time()
    with _lock:
        rec = _codes.get(email)
        if rec and now - rec["sent"] < RESEND_GAP:
            raise HTTPException(429, f"{int(RESEND_GAP - (now - rec['sent'])) + 1}초 뒤에 다시 요청해주세요")
        log = _sent[email]
        while log and now - log[0] > 86400:
            log.popleft()
        if len(log) >= PER_EMAIL_DAY:
            raise HTTPException(429, "이 이메일로는 오늘 더 보낼 수 없어요. 내일 다시 시도해주세요")
        today = time.strftime("%Y-%m-%d")
        if _daily["day"] != today:
            _daily.update(day=today, n=0)
        if _daily["n"] >= DAILY_CAP:
            raise HTTPException(503, "오늘 보낼 수 있는 인증 메일이 모두 소진됐어요. 내일 다시 시도해주세요")
        code = f"{secrets.randbelow(1_000_000):06d}"
        _codes[email] = {"mac": code_mac(email, code), "exp": now + CODE_TTL, "tries": 0, "sent": now}
        log.append(now)
        _daily["n"] += 1
    try:
        send_code_mail(email, code)
    except Exception:
        with _lock:
            _codes.pop(email, None)
        raise HTTPException(502, "인증 메일을 보내지 못했어요. 잠시 후 다시 시도해주세요")
    return {"ok": True, "expires_in": CODE_TTL}


@router.post("/email/verify")
def verify_code(body: VerifyIn, request: Request):
    email, code = norm_email(body.email), body.code.strip()
    limit("verify:" + client_ip(request), 30, 600)
    now = time.time()
    with _lock:
        rec = _codes.get(email)
        if not rec or now > rec["exp"]:
            _codes.pop(email, None)
            raise HTTPException(400, "인증번호가 만료됐어요. 다시 받아주세요")
        rec["tries"] += 1
        if not hmac.compare_digest(rec["mac"], code_mac(email, code)):
            left = MAX_TRIES - rec["tries"]
            if left <= 0:
                _codes.pop(email, None)
                raise HTTPException(400, "인증번호를 5번 틀렸어요. 인증번호를 다시 받아주세요")
            raise HTTPException(400, f"인증번호가 틀렸어요 (남은 기회 {left}번)")
        _codes.pop(email, None)
        for t, (_, exp) in list(_tokens.items()):  # 만료된 토큰 정리
            if now > exp:
                del _tokens[t]
        token = secrets.token_urlsafe(32)
        _tokens[token] = (email, now + TOKEN_TTL)
    return {"signup_token": token, "email": email}


@router.post("/signup")
def signup(body: SignupIn, request: Request):
    need_config()
    limit("signup:" + client_ip(request), 20, 3600)
    sid, nm, pw = body.student_id.strip(), body.nickname.strip(), body.password
    if not ID_RE.match(sid):
        raise HTTPException(400, {"msg": "아이디는 영문·숫자·_ 4~20자로 입력해주세요", "field": "id"})
    if not 2 <= len(nm) <= 12:
        raise HTTPException(400, {"msg": "닉네임은 2~12자로 입력해주세요", "field": "nm"})
    if not 6 <= len(pw) <= 64:
        raise HTTPException(400, {"msg": "비밀번호는 6자 이상이어야 해요", "field": "pw"})
    with _lock:
        ent = _tokens.get(body.signup_token)
    if not ent or time.time() > ent[1]:
        raise HTTPException(401, {"msg": "이메일 인증이 만료됐어요. 다시 인증해주세요", "field": "email"})
    email = ent[0]
    if user_exists("student_id", sid):
        raise HTTPException(409, {"msg": "이미 사용 중인 아이디입니다.", "field": "id"})
    if user_exists("nickname", nm):
        raise HTTPException(409, {"msg": "이미 사용 중인 닉네임입니다.", "field": "nm"})
    if user_exists("email", email):
        raise HTTPException(409, {"msg": "이미 가입된 이메일이에요", "field": "email"})
    with _lock:  # 토큰은 한 번만 쓸 수 있다 (동시에 두 번 보내도 한쪽만 통과)
        if _tokens.pop(body.signup_token, None) is None:
            raise HTTPException(401, {"msg": "이메일 인증이 만료됐어요. 다시 인증해주세요", "field": "email"})
    st, _ = supabase("POST", "users", {"student_id": sid, "nickname": nm, "password": hash_pw(pw), "email": email},
                     prefer="return=minimal")
    if st == 409:  # 거의 동시에 같은 아이디/닉네임으로 가입한 경우
        with _lock:
            _tokens[body.signup_token] = ent
        raise HTTPException(409, "이미 사용 중인 아이디·닉네임·이메일이 있어요")
    if st not in (200, 201, 204):
        with _lock:
            _tokens[body.signup_token] = ent
        raise HTTPException(502, "가입 중 오류가 발생했어요. 잠시 후 다시 시도해주세요")
    return {"studentId": sid, "nickname": nm}


@router.post("/login")
def login(body: LoginIn, request: Request):
    need_config()
    sid, pw = body.student_id.strip(), body.password
    limit("login-ip:" + client_ip(request), 30, 600)
    limit("login-id:" + sid.lower(), 10, 600, "로그인 시도가 너무 많아요. 10분 뒤에 다시 시도해주세요")
    u = None
    if ID_RE.match(sid):
        st, rows = supabase("GET", f"users?select=id,student_id,nickname,password&student_id=eq.{sid}&limit=1")
        if st != 200:
            raise HTTPException(502, "로그인 중 오류가 발생했어요. 잠시 후 다시 시도해주세요")
        u = rows[0] if rows else None
    if not u:
        check_pw(pw, _DUMMY_HASH)
        raise HTTPException(401, "아이디 또는 비밀번호가 올바르지 않습니다.")
    if not check_pw(pw, u["password"] or ""):
        raise HTTPException(401, "아이디 또는 비밀번호가 올바르지 않습니다.")
    if not (u["password"] or "").startswith("scrypt$"):  # 평문 비밀번호 → 해시로 교체
        supabase("PATCH", f"users?id=eq.{u['id']}", {"password": hash_pw(pw)}, prefer="return=minimal")
    return {"studentId": u["student_id"], "nickname": u["nickname"]}
