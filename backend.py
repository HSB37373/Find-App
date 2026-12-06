"""찾았대 DB · API — 회원가입(학교 이메일 인증) · 게시판 · 1:1 채팅 · 매너 평가 · 사진 저장.

저장소: SQLite 파일 data/findapp.db, 사진은 data/uploads/ (둘 다 깃에 올리지 않음).
server.py 가 이 라우터를 붙이고, 서버 시작 때 init_db() 를 부른다.

로그인 상태: 로그인하면 무작위 토큰을 주고, 앱은 매 요청에 'Authorization: Bearer <토큰>' 을 붙인다.
(쿠키를 쓰지 않는 이유: 공개 주소 ahnbi4.suwon.ac.kr:5400 을 다른 학생 앱들과 같이 쓰므로 쿠키가 섞일 수 있음)

인증 메일(SMTP) — 서버를 띄우는 셸에 환경변수로 넣는다 (코드·저장소에 비밀번호를 넣지 말 것):
    export SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USER=보내는주소@gmail.com SMTP_PASS=앱비밀번호16자리
    [export SMTP_FROM=보내는주소@gmail.com]
인증 메일은 Brevo API(BREVO_API_KEY·BREVO_SENDER_EMAIL, 성후 auth.py 에서 이식) 또는 SMTP 로 보낸다.
둘 다 없으면 메일 대신 서버 로그에 '[인증코드]' 줄로 코드를 적는다(DEV_SHOW_CODE=1 이면 응답에도 넣음).
시험용으로 DEV_SHOW_CODE=1 을 주면 (SMTP 미설정일 때만) 앱 화면에도 코드를 보여 준다 — 공개 운영 때는 쓰지 말 것.
"""
import base64
import binascii
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import smtplib
import urllib.error
import urllib.request
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("FINDAPP_DATA", BASE / "data"))
DB_PATH = DATA / "findapp.db"
UPLOADS = DATA / "uploads"
SAMPLES = BASE / "samples.json"

SCHOOL = "수원대학교"
SCHOOL_EMAIL_DOMAIN = "suwon.ac.kr"          # index.html 의 SCHOOL_EMAIL_DOMAIN 과 같게
SID_RE = re.compile(r"^[0-9]{6,12}$")         # 학번
NICK_RE = re.compile(r"^[0-9A-Za-z가-힣_]{2,12}$")
EMAIL_LOCAL_RE = re.compile(r"^[a-z0-9._%+-]{1,64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEEP_IMG_RE = re.compile(r"^(images|uploads)/[A-Za-z0-9._-]+\.(jpg|jpeg|png|webp)$")
CATEGORIES = {"전자기기", "가방/지갑", "카드/신분증", "의류", "문구류", "스포츠용품", "기타"}

CODE_TTL = 10 * 60          # 인증 코드 유효 시간
CODE_COOLDOWN = 60          # 같은 이메일로 다시 보내기까지
CODE_MAX_TRIES = 5          # 코드 틀릴 수 있는 횟수
# 메일 남용 방지(성후 auth.py 기준): 주소당 하루 5통, IP당 시간당 10통, 서버 전체 하루 250통(Brevo 무료 300통 아래)
PER_EMAIL_DAY = 5
PER_IP_HOUR = 10
EMAIL_DAILY_CAP = int(os.environ.get("EMAIL_DAILY_CAP", "250"))
SESSION_TTL = 30 * 24 * 3600
MAX_IMG_BYTES = 8 * 1024 * 1024
IMG_MAX_SIDE = 1600

router = APIRouter()


# ── DB ────────────────────────────────────────────────────────────────
SCHEMA = """
create table if not exists meta(key text primary key, value text);
create table if not exists users(
  id          integer primary key,
  student_id  text not null unique,
  email       text not null unique,
  nickname    text not null unique,
  pw_hash     text not null,
  is_sample   integer not null default 0,          -- 샘플 글쓴이 (로그인 불가, 자동 답장)
  created_at  text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
create table if not exists pending_signups(          -- 인증 코드를 기다리는 가입 신청
  email       text primary key,
  student_id  text not null,
  nickname    text not null,
  pw_hash     text not null,
  code_hash   text not null,
  attempts    integer not null default 0,
  sent_at     real not null,
  expires_at  real not null);
create table if not exists pending_resets(           -- 비밀번호 찾기: 인증 코드를 기다리는 요청
  email       text primary key,
  code_hash   text not null,
  attempts    integer not null default 0,
  sent_at     real not null,
  expires_at  real not null);
create table if not exists sessions(
  token_hash  text primary key,
  user_id     integer not null references users(id) on delete cascade,
  expires_at  real not null);
create table if not exists posts(
  id            integer primary key,
  author_id     integer not null references users(id) on delete cascade,
  type          text not null check (type in ('lost','found')),
  title         text not null,
  category      text not null,
  location      text not null,
  date          text not null,
  description   text not null default '',
  status        text not null default 'active' check (status in ('active','resolved')),
  resolved_with integer references users(id) on delete set null,   -- 해결을 도와준 사람
  views         integer not null default 0,
  img           text,
  coords        text,                                             -- JSON {lat,lng,addr,detail}
  univ          text not null,
  created_at    text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
create table if not exists post_likes(
  post_id integer not null references posts(id) on delete cascade,
  user_id integer not null references users(id) on delete cascade,
  primary key (post_id, user_id));
create table if not exists post_views(
  post_id integer not null references posts(id) on delete cascade,
  user_id integer not null references users(id) on delete cascade,
  primary key (post_id, user_id));
create table if not exists chat_rooms(                 -- 게시물 하나에 문의한 사람마다 방 하나
  id           integer primary key,
  post_id      integer not null references posts(id) on delete cascade,
  owner_id     integer not null references users(id) on delete cascade,   -- 글쓴이
  guest_id     integer not null references users(id) on delete cascade,   -- 문의한 사람
  owner_read   integer not null default 0,              -- 마지막으로 읽은 메시지 id
  guest_read   integer not null default 0,
  owner_hidden integer not null default 0,              -- 채팅방 나가기 (새 메시지가 오면 다시 보임)
  guest_hidden integer not null default 0,
  created_at   text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  unique (post_id, guest_id));
create table if not exists chat_messages(
  id         integer primary key,
  room_id    integer not null references chat_rooms(id) on delete cascade,
  sender_id  integer not null references users(id) on delete cascade,
  body       text not null,
  img        text,                                    -- 사진 메시지 (uploads/…)
  created_at text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
create index if not exists chat_messages_room on chat_messages(room_id, id);
create table if not exists reviews(
  id         integer primary key,
  post_id    integer references posts(id) on delete set null,
  from_id    integer not null references users(id) on delete cascade,
  to_id      integer not null references users(id) on delete cascade,
  good_tags  text not null default '[]',
  bad_tags   text not null default '[]',
  comment    text,
  returned   integer not null default 0,                -- to 가 물건을 찾아준 사람인지
  created_at text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  unique (post_id, from_id, to_id));
create table if not exists inquiries(                  -- 고객센터 문의 (답변은 운영자가 DB 의 reply 칸에 입력)
  id         integer primary key,
  user_id    integer not null references users(id) on delete cascade,
  kind       text not null,                            -- bug|inconvenience|suggestion|report|other
  body       text not null,
  img        text,                                     -- 선택: 화면 캡처 (uploads/…)
  status     text not null default 'open',             -- open|answered|closed
  reply      text,
  replied_at text,
  seen_reply integer not null default 0,
  created_at text not null default (strftime('%Y-%m-%dT%H:%M:%SZ','now')));
"""


@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("pragma foreign_keys = on")
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def init_db():
    DATA.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.execute("pragma journal_mode = wal")
        con.executescript(SCHEMA)
        # 예전 DB 에는 채팅 사진 칸이 없다
        if "img" not in [c[1] for c in con.execute("pragma table_info(chat_messages)")]:
            con.execute("alter table chat_messages add column img text")
        # 예전 DB 에는 동의 기록 칸이 없다 (가입 때 동의한 약관 버전·시각·항목 JSON)
        for t in ("users", "pending_signups"):
            if "consent" not in [c[1] for c in con.execute(f"pragma table_info({t})")]:
                con.execute(f"alter table {t} add column consent text")
        now = time.time()
        con.execute("delete from sessions where expires_at < ?", (now,))
        con.execute("delete from pending_signups where expires_at < ?", (now - 86400,))
        con.execute("delete from pending_resets where expires_at < ?", (now - 86400,))
        if not con.execute("select 1 from meta where key='seeded'").fetchone():
            seed_samples(con)
            con.execute("insert into meta(key, value) values('seeded', ?)", (str(int(now)),))


def load_samples():
    return json.loads(SAMPLES.read_text(encoding="utf-8"))


def seed_samples(con):
    """처음 한 번만 샘플 글쓴이·게시물·리뷰를 넣는다 (지워도 다시 생기지 않음)."""
    s = load_samples()
    helper = s["helper_default"]
    ids = {}
    for nick in s["authors"]:
        con.execute("insert or ignore into users(student_id, email, nickname, pw_hash, is_sample) values(?,?,?,?,1)",
                    (f"sample:{nick}", f"{nick}@sample.invalid", nick, "!"))
        ids[nick] = con.execute("select id from users where nickname=?", (nick,)).fetchone()[0]
    post_ids = {}
    for p in s["posts"]:
        rw = helper if p.get("resolved_with") == "$HELPER" else p.get("resolved_with")
        cur = con.execute(
            "insert into posts(author_id,type,title,category,location,date,description,status,resolved_with,views,img,coords,univ)"
            " values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ids[p["author"]], p["type"], p["title"], p["category"], p["location"], p["date"], p.get("desc") or "",
             p.get("status", "active"), ids.get(rw), p.get("views", 0), p.get("img"),
             json.dumps(p["coords"], ensure_ascii=False) if p.get("coords") else None, SCHOOL))
        post_ids[p["title"]] = cur.lastrowid
    for r in s["reviews"]:
        to = helper if r["to"] == "$HELPER" else r["to"]
        con.execute("insert or ignore into reviews(post_id,from_id,to_id,good_tags,bad_tags,comment,returned) values(?,?,?,?,?,?,?)",
                    (post_ids.get(r.get("post")), ids[r["from"]], ids[to], json.dumps(r.get("good", []), ensure_ascii=False),
                     json.dumps(r.get("bad", []), ensure_ascii=False), r.get("comment"), 1 if r.get("returned") else 0))


# ── 공통 도구 ─────────────────────────────────────────────────────────
def err(status, msg, field=None):
    """앱이 받는 오류 형식: {"detail": {"msg": "...", "field": "sid|email|nick|pw|code"}}"""
    return HTTPException(status, {"msg": msg, "field": field})


_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def limit(key, n, window, msg="요청이 너무 많아요. 잠시 후 다시 시도해 주세요."):
    now = time.time()
    with _hits_lock:
        q = _hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= n:
            raise err(429, msg)
        q.append(now)


def client_ip(request: Request):
    """프록시가 덮어쓰는 X-Real-IP 우선. X-Forwarded-For 첫 값은 접속자가 넣을 수 있어 제한을 우회당한다(성후)."""
    return ((request.headers.get("x-real-ip") or "").strip()
            or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or request.client.host)


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
    except ValueError:
        return False
    return hmac.compare_digest(calc.hex(), h)


_DUMMY_HASH = hash_pw(secrets.token_hex(8))  # 없는 학번도 같은 시간이 걸리게


def new_session(con, user_id):
    token = secrets.token_urlsafe(32)
    con.execute("insert into sessions(token_hash, user_id, expires_at) values(?,?,?)",
                (sha(token), user_id, time.time() + SESSION_TTL))
    return token


def current_user(authorization: Optional[str] = Header(None)):
    token = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
    if token:
        with db() as con:
            row = con.execute("select u.id, u.nickname from sessions s join users u on u.id = s.user_id"
                              " where s.token_hash = ? and s.expires_at > ?", (sha(token), time.time())).fetchone()
        if row:
            return {"id": row["id"], "nickname": row["nickname"], "token": token}
    raise err(401, "로그인이 필요해요")


def user_id_by_nick(con, nick):
    row = con.execute("select id from users where nickname = ?", ((nick or "").strip(),)).fetchone()
    return row["id"] if row else None


# ── 인증 메일 ─────────────────────────────────────────────────────────
def smtp_ready():
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS"))


def brevo_ready():
    return all(os.environ.get(k) for k in ("BREVO_API_KEY", "BREVO_SENDER_EMAIL"))


def mail_provider():
    """/api/health 표시용: brevo / smtp / log"""
    return "brevo" if brevo_ready() else "smtp" if smtp_ready() else "log"


_sent_by_email = defaultdict(deque)   # 주소 -> 최근 24시간 발송 시각
_daily = {"day": "", "n": 0}          # 서버 전체 하루 발송 수


def mail_budget(email, request: Request):
    """발송 전 남용 한도 확인(성후 auth.py 에서 이식). 넘으면 429/503."""
    limit("mail-ip:" + client_ip(request), PER_IP_HOUR, 3600, "인증 메일 요청이 너무 많아요. 잠시 후 다시 시도해 주세요.")
    now = time.time()
    with _hits_lock:
        log = _sent_by_email[email]
        while log and now - log[0] > 86400:
            log.popleft()
        if len(log) >= PER_EMAIL_DAY:
            raise err(429, "이 이메일로는 오늘 더 보낼 수 없어요. 내일 다시 시도해 주세요.", "email")
        today = time.strftime("%Y-%m-%d")
        if _daily["day"] != today:
            _daily.update(day=today, n=0)
        if _daily["n"] >= EMAIL_DAILY_CAP:
            raise HTTPException(503, "오늘 보낼 수 있는 인증 메일이 모두 소진됐어요. 내일 다시 시도해 주세요.")
        log.append(now)
        _daily["n"] += 1


def send_code_brevo(email, code):
    """Brevo 트랜잭션 메일 API (성후 auth.py 의 send_code_mail). 인증번호는 로그에 남기지 않는다."""
    body = {
        "sender": {"name": "찾았대", "email": os.environ["BREVO_SENDER_EMAIL"]},
        "to": [{"email": email}],
        "subject": "[찾았대] 회원가입 인증번호",
        "textContent": f"찾았대 인증 코드: {code}\n\n{CODE_TTL // 60}분 안에 앱에 입력해 주세요.\n본인이 가입하지 않았다면 이 메일은 무시하세요.",
        "htmlContent": "<div style='font-family:sans-serif;font-size:15px;line-height:1.6'>"
                       "<h2>찾았대 학교 이메일 인증</h2><p>아래 인증 코드를 찾았대 앱에 입력해 주세요.</p>"
                       f"<p style='font-size:28px;font-weight:700;letter-spacing:6px'>{code}</p>"
                       f"<p>{CODE_TTL // 60}분 안에 입력해 주세요. 본인이 가입하지 않았다면 이 메일은 무시하세요.</p></div>",
    }
    req = urllib.request.Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(body).encode(), method="POST",
                                 headers={"api-key": os.environ["BREVO_API_KEY"], "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()
    except urllib.error.HTTPError as e:
        print(f"[auth] Brevo 발송 실패 {e.code}: {e.read()[:300]!r}", flush=True)
        raise err(502, "인증 메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요.")
    except OSError as e:
        print(f"[auth] Brevo 연결 실패: {e!r}", flush=True)
        raise err(502, "인증 메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요.")


def code_hash(email, code):
    return sha(f"{email}:{code}")


def send_code(email, code):
    if brevo_ready():
        send_code_brevo(email, code)
        return
    if not smtp_ready():
        print(f"[인증코드] {email} → {code}  (메일 미설정: 메일 대신 로그에 기록)", flush=True)
        return
    sender = os.environ.get("SMTP_FROM") or os.environ["SMTP_USER"]
    msg = EmailMessage()
    msg["Subject"] = "[찾았대] 회원가입 인증번호"
    msg["From"] = formataddr(("찾았대", sender))
    msg["To"] = email
    msg.set_content(f"찾았대 인증 코드: {code}\n\n{CODE_TTL // 60}분 안에 앱에 입력해 주세요.\n"
                    "본인이 가입하지 않았다면 이 메일은 무시하세요.")
    msg.add_alternative(
        f"<h2>찾았대 학교 이메일 인증</h2><p>아래 인증 코드를 찾았대 앱에 입력해 주세요.</p>"
        f"<p style='font-size:28px;font-weight:bold;letter-spacing:6px'>{code}</p>"
        f"<p>{CODE_TTL // 60}분 안에 입력해 주세요. 본인이 가입하지 않았다면 이 메일은 무시하세요.</p>", subtype="html")
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587"))
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15) as s:
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as s:
                s.starttls()
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        print("인증 메일 발송 실패:", type(e).__name__, str(e)[:200], flush=True)
        raise err(502, "인증 메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요.")


def code_response(email, code):
    out = {"email": email}
    if os.environ.get("DEV_SHOW_CODE") == "1" and mail_provider() == "log":
        out["dev_code"] = code
    return out


# ── 회원가입 · 로그인 ─────────────────────────────────────────────────
class SignupIn(BaseModel):
    student_id: str
    email: str
    nickname: str
    password: str
    consent: dict | None = None   # {"version": "...", "at": "...", "items": ["terms","privacy","content"]}


CONSENT_REQUIRED = {"terms", "privacy", "content"}   # 이용약관 · 개인정보 수집이용 · 사진/채팅 저장 안내


def check_consent(c):
    """필수 동의 항목이 모두 들어 있어야 가입할 수 있다. 기록용 JSON 문자열을 돌려준다."""
    items = set(c.get("items") or []) if isinstance(c, dict) else set()
    if not CONSENT_REQUIRED <= items:
        raise err(400, "필수 약관에 모두 동의해 주세요.", "agree")
    return json.dumps({"version": str(c.get("version", ""))[:32], "at": str(c.get("at", ""))[:40],
                       "items": sorted(items & CONSENT_REQUIRED)}, ensure_ascii=False)


class VerifyIn(BaseModel):
    email: str
    code: str


class ResetIn(BaseModel):
    email: str
    code: str
    password: str


class EmailIn(BaseModel):
    email: str


class LoginIn(BaseModel):
    student_id: str = ""
    email: str = ""      # 학번 대신 학교 이메일로 로그인할 때
    password: str


def taken_fields(con, sid, nick, email):
    f = []
    if con.execute("select 1 from users where student_id = ?", (sid,)).fetchone():
        f.append("sid")
    if con.execute("select 1 from users where email = ?", (email,)).fetchone():
        f.append("email")
    if con.execute("select 1 from users where nickname = ?", (nick,)).fetchone():
        f.append("nick")
    return f


@router.post("/api/auth/signup")
def signup(body: SignupIn, request: Request):
    limit("signup:" + client_ip(request), 10, 600)
    sid, nick, pw = body.student_id.strip(), body.nickname.strip(), body.password
    email = body.email.strip().lower()
    local, _, domain = email.partition("@")
    if not SID_RE.match(sid):
        raise err(400, "학번을 숫자로 정확히 입력해 주세요.", "sid")
    if domain != SCHOOL_EMAIL_DOMAIN or not EMAIL_LOCAL_RE.match(local):
        raise err(400, f"학교 이메일(@{SCHOOL_EMAIL_DOMAIN})로만 가입할 수 있어요.", "email")
    if not NICK_RE.match(nick):
        raise err(400, "닉네임은 한글·영문·숫자 2~12자로 정해 주세요.", "nick")
    if not 6 <= len(pw) <= 72:
        raise err(400, "비밀번호는 6~72자로 정해 주세요.", "pw")
    consent = check_consent(body.consent)
    now = time.time()
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with db() as con:
        taken = taken_fields(con, sid, nick, email)
        if taken:
            raise HTTPException(409, {"msg": "이미 가입된 정보가 있어요.", "fields": taken})
        pend = con.execute("select sent_at from pending_signups where email = ?", (email,)).fetchone()
        if pend and now - pend["sent_at"] < CODE_COOLDOWN:
            raise err(429, f"{int(CODE_COOLDOWN - (now - pend['sent_at'])) + 1}초 뒤에 다시 시도해 주세요.")
        con.execute("insert or replace into pending_signups(email,student_id,nickname,pw_hash,code_hash,attempts,sent_at,expires_at,consent)"
                    " values(?,?,?,?,?,0,?,?,?)", (email, sid, nick, hash_pw(pw), code_hash(email, code), now, now + CODE_TTL, consent))
    mail_budget(email, request)
    send_code(email, code)
    return code_response(email, code)


@router.post("/api/auth/resend")
def resend(body: EmailIn, request: Request):
    limit("resend:" + client_ip(request), 10, 600)
    email, now = body.email.strip().lower(), time.time()
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with db() as con:
        pend = con.execute("select sent_at from pending_signups where email = ?", (email,)).fetchone()
        if not pend:
            raise err(400, "가입 신청 정보가 없어요. 가입 정보를 다시 입력해 주세요.", "code")
        if now - pend["sent_at"] < CODE_COOLDOWN:
            raise err(429, f"{int(CODE_COOLDOWN - (now - pend['sent_at'])) + 1}초 뒤에 다시 시도해 주세요.")
        con.execute("update pending_signups set code_hash=?, attempts=0, sent_at=?, expires_at=? where email=?",
                    (code_hash(email, code), now, now + CODE_TTL, email))
    mail_budget(email, request)
    send_code(email, code)
    return code_response(email, code)


@router.post("/api/auth/verify")
def verify(body: VerifyIn, request: Request):
    limit("verify:" + client_ip(request), 30, 300)
    email, code, now = body.email.strip().lower(), body.code.strip(), time.time()
    con = sqlite3.connect(DB_PATH, timeout=10)  # 틀린 횟수는 오류를 내기 전에 저장해야 해서 직접 커밋
    con.row_factory = sqlite3.Row
    try:
        p = con.execute("select * from pending_signups where email = ?", (email,)).fetchone()
        if not p or p["expires_at"] < now:
            raise err(400, "인증 코드가 만료되었어요. 코드를 다시 받아 주세요.", "code")
        if p["attempts"] >= CODE_MAX_TRIES:
            raise err(400, "코드를 여러 번 틀렸어요. 코드를 다시 받아 주세요.", "code")
        if not hmac.compare_digest(code_hash(email, code), p["code_hash"]):
            con.execute("update pending_signups set attempts = attempts + 1 where email = ?", (email,))
            con.commit()
            raise err(400, "인증 코드가 틀렸어요.", "code")
        taken = taken_fields(con, p["student_id"], p["nickname"], email)
        if taken:
            con.execute("delete from pending_signups where email = ?", (email,))
            con.commit()
            raise HTTPException(409, {"msg": "그사이 다른 사람이 같은 학번이나 닉네임으로 가입했어요. 가입 정보를 다시 입력해 주세요.",
                                      "fields": taken})
        cur = con.execute("insert into users(student_id, email, nickname, pw_hash, consent) values(?,?,?,?,?)",
                          (p["student_id"], email, p["nickname"], p["pw_hash"], p["consent"]))
        con.execute("delete from pending_signups where email = ?", (email,))
        token = new_session(con, cur.lastrowid)
        con.commit()
        return {"token": token, "user": {"id": cur.lastrowid, "nickname": p["nickname"]}}
    finally:
        con.close()


@router.post("/api/auth/forgot")
def forgot(body: EmailIn, request: Request):
    """비밀번호 찾기 1단계: 가입된 학교 이메일이면 인증 코드를 보낸다.
    가입 여부는 응답으로 구분되지 않게 같은 모양으로 답한다(계정 존재 여부 캐기 방지)."""
    limit("forgot:" + client_ip(request), 10, 600)
    email, now = body.email.strip().lower(), time.time()
    with db() as con:
        u = con.execute("select id from users where email = ? and is_sample = 0", (email,)).fetchone()
        if not u:
            return {"email": email}
        pend = con.execute("select sent_at from pending_resets where email = ?", (email,)).fetchone()
        if pend and now - pend["sent_at"] < CODE_COOLDOWN:
            raise err(429, f"{int(CODE_COOLDOWN - (now - pend['sent_at'])) + 1}초 뒤에 다시 시도해 주세요.")
        code = f"{secrets.randbelow(10 ** 6):06d}"
        con.execute("insert or replace into pending_resets(email, code_hash, attempts, sent_at, expires_at) values(?,?,0,?,?)",
                    (email, code_hash(email, code), now, now + CODE_TTL))
    mail_budget(email, request)
    send_code(email, code)
    return code_response(email, code)


@router.post("/api/auth/reset")
def reset_password(body: ResetIn, request: Request):
    """비밀번호 찾기 2단계: 코드가 맞으면 새 비밀번호로 바꾸고, 기존 로그인은 모두 풀어 버린다."""
    limit("reset:" + client_ip(request), 20, 600)
    email, code, pw, now = body.email.strip().lower(), body.code.strip(), body.password, time.time()
    if not 6 <= len(pw) <= 72:
        raise err(400, "비밀번호는 6~72자로 정해 주세요.", "pw")
    with db() as con:
        p = con.execute("select * from pending_resets where email = ?", (email,)).fetchone()
        if not p or p["expires_at"] < now:
            raise err(400, "인증 코드가 만료됐어요. 코드를 다시 받아 주세요.", "code")
        if p["attempts"] >= CODE_MAX_TRIES:
            raise err(400, "코드를 여러 번 틀렸어요. 코드를 다시 받아 주세요.", "code")
        if not hmac.compare_digest(code_hash(email, code), p["code_hash"]):
            con.execute("update pending_resets set attempts = attempts + 1 where email = ?", (email,))
            con.commit()
            raise err(400, "인증 코드가 틀렸어요.", "code")
        u = con.execute("select id from users where email = ? and is_sample = 0", (email,)).fetchone()
        if not u:
            raise err(400, "가입 정보를 찾을 수 없어요.", "code")
        con.execute("update users set pw_hash = ? where id = ?", (hash_pw(pw), u["id"]))
        con.execute("delete from sessions where user_id = ?", (u["id"],))
        con.execute("delete from pending_resets where email = ?", (email,))
        con.commit()
    return {"ok": True}


@router.post("/api/auth/login")
def login(body: LoginIn, request: Request):
    sid, email = body.student_id.strip(), body.email.strip().lower()
    key = sid or email
    limit("login:" + client_ip(request), 30, 300)
    limit("login-sid:" + key, 10, 600, "로그인 시도가 너무 많아요. 10분 뒤에 다시 시도해 주세요.")
    with db() as con:
        if email:   # 학번 대신 학교 이메일로 로그인
            u = con.execute("select id, nickname, pw_hash from users where email = ? and is_sample = 0", (email,)).fetchone()
        else:
            u = con.execute("select id, nickname, pw_hash from users where student_id = ? and is_sample = 0", (sid,)).fetchone()
        if not check_pw(body.password, u["pw_hash"] if u else _DUMMY_HASH) or not u:
            raise err(401, "학번(이메일) 또는 비밀번호가 올바르지 않습니다.")
        token = new_session(con, u["id"])
    return {"token": token, "user": {"id": u["id"], "nickname": u["nickname"]}}


@router.get("/api/auth/me")
def me(user=Depends(current_user)):
    with db() as con:
        u = con.execute("select student_id, email, consent from users where id = ?", (user["id"],)).fetchone()
    consent = None
    try:
        consent = json.loads(u["consent"]) if u and u["consent"] else None
    except Exception:
        pass
    return {"id": user["id"], "nickname": user["nickname"], "student_id": u["student_id"] if u else None,
            "email": u["email"] if u else None, "consent": consent}


class PasswordIn(BaseModel):
    current_password: str = ""
    password: str


@router.post("/api/auth/password")
def change_password(body: PasswordIn, request: Request, user=Depends(current_user)):
    """로그인한 사용자의 비밀번호 변경. 다른 기기의 로그인은 풀고 지금 기기만 남긴다."""
    limit("pwchange:" + str(user["id"]), 5, 600)
    if not 6 <= len(body.password) <= 72:
        raise err(400, "비밀번호는 6~72자로 정해 주세요.", "pw")
    with db() as con:
        row = con.execute("select pw_hash from users where id = ?", (user["id"],)).fetchone()
        if not row or not check_pw(body.current_password, row["pw_hash"]):
            raise err(400, "현재 비밀번호가 맞지 않아요.", "pw")
        con.execute("update users set pw_hash = ? where id = ?", (hash_pw(body.password), user["id"]))
        con.execute("delete from sessions where user_id = ? and token_hash != ?", (user["id"], sha(user["token"])))
    return {"ok": True}


@router.post("/api/auth/logout")
def logout(user=Depends(current_user)):
    with db() as con:
        con.execute("delete from sessions where token_hash = ?", (sha(user["token"]),))
    return {"ok": True}


@router.get("/api/users/exists")
def user_exists(nickname: str, user=Depends(current_user)):
    with db() as con:
        return {"exists": user_id_by_nick(con, nickname) is not None}


@router.get("/api/samples")
def samples():
    """데모 모드(?demo=1)가 쓰는 샘플 데이터."""
    return load_samples()


# ── 사진 ──────────────────────────────────────────────────────────────
def save_image(value):
    """앱이 보낸 사진(data:image/...;base64) → JPEG 파일로 저장하고 'uploads/파일명' 을 돌려준다.
    이미 저장된 경로(images/…, uploads/…)는 그대로 둔다."""
    if not value:
        return None
    if KEEP_IMG_RE.match(value) and (BASE / value).is_file() or (value.startswith("uploads/") and KEEP_IMG_RE.match(value)
                                                                  and (UPLOADS / value[8:]).is_file()):
        return value
    m = re.match(r"^data:image/[a-z0-9.+-]+;base64,", value)
    if not m:
        raise err(400, "사진 형식을 읽을 수 없어요.")
    if len(value) > MAX_IMG_BYTES * 4 // 3 + 100:
        raise err(413, "사진이 너무 커요 (최대 8MB).")
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(base64.b64decode(value[m.end():], validate=True))))
        img = img.convert("RGB")
        img.thumbnail((IMG_MAX_SIDE, IMG_MAX_SIDE))
    except (binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise err(400, "사진 파일을 읽을 수 없어요.")
    name = f"{uuid.uuid4().hex}.jpg"
    img.save(UPLOADS / name, "JPEG", quality=85)  # 다시 저장하면서 위치 정보(EXIF)도 지워진다
    return f"uploads/{name}"


def drop_image(con, path):
    """더 이상 어떤 게시물도 쓰지 않는 업로드 사진 파일을 지운다."""
    if path and path.startswith("uploads/") and not con.execute("select 1 from posts where img = ?", (path,)).fetchone():
        (UPLOADS / path[8:]).unlink(missing_ok=True)


@router.get("/uploads/{name}")
def uploaded(name: str):
    if not re.match(r"^[0-9a-f]{32}\.jpg$", name) or not (UPLOADS / name).is_file():
        raise HTTPException(404)
    return FileResponse(UPLOADS / name, headers={"Cache-Control": "public, max-age=31536000, immutable"})


# ── 게시판 ────────────────────────────────────────────────────────────
class Coords(BaseModel):
    lat: float
    lng: float
    addr: str = ""
    detail: str = ""


class PostIn(BaseModel):
    type: str
    title: str
    category: str
    location: str
    date: str
    desc: str = ""
    img: Optional[str] = None
    coords: Optional[Coords] = None


class StatusIn(BaseModel):
    status: str
    resolved_with: Optional[str] = None


POST_SQL = ("select p.*, a.nickname as author, r.nickname as resolved_nick from posts p"
            " join users a on a.id = p.author_id left join users r on r.id = p.resolved_with")


def likes_of(con, post_ids):
    out = defaultdict(list)
    if post_ids:
        q = ",".join("?" * len(post_ids))
        for row in con.execute(f"select l.post_id, u.nickname from post_likes l join users u on u.id = l.user_id"
                               f" where l.post_id in ({q}) order by l.rowid", list(post_ids)):
            out[row["post_id"]].append(row["nickname"])
    return out


def post_out(row, likes):
    return {"id": row["id"], "type": row["type"], "title": row["title"], "category": row["category"],
            "location": row["location"], "date": row["date"], "desc": row["description"], "status": row["status"],
            "views": row["views"], "img": row["img"], "coords": json.loads(row["coords"]) if row["coords"] else None,
            "univ": row["univ"], "author": row["author"], "resolved_with": row["resolved_nick"],
            "likes": likes.get(row["id"], []), "created_at": row["created_at"]}


def get_post(con, pid):
    row = con.execute(POST_SQL + " where p.id = ?", (pid,)).fetchone()
    if not row:
        raise err(404, "게시물을 찾을 수 없어요.")
    return row


def own_post(con, pid, user):
    row = get_post(con, pid)
    if row["author_id"] != user["id"]:
        raise err(403, "내 게시물만 바꿀 수 있어요.")
    return row


def clean_post(b: PostIn):
    t = lambda s, n: (s or "").strip()[:n]
    title, loc, desc = t(b.title, 50), t(b.location, 120), t(b.desc, 300)
    if b.type not in ("lost", "found"):
        raise err(400, "분실물·습득물 중에서 골라 주세요.")
    if not title:
        raise err(400, "물품명을 입력해 주세요.")
    if b.category not in CATEGORIES:
        raise err(400, "카테고리를 골라 주세요.")
    if not DATE_RE.match(b.date or ""):
        raise err(400, "날짜를 골라 주세요.")
    if b.type == "found" and not b.coords:
        raise err(400, "주운 위치를 지도에 핀으로 찍어 주세요.")
    coords = None
    if b.coords:
        if not (-90 <= b.coords.lat <= 90 and -180 <= b.coords.lng <= 180):
            raise err(400, "지도 위치가 올바르지 않아요.")
        coords = json.dumps({"lat": b.coords.lat, "lng": b.coords.lng, "addr": t(b.coords.addr, 200),
                             "detail": t(b.coords.detail, 50)}, ensure_ascii=False)
    return {"type": b.type, "title": title, "category": b.category, "location": loc or "위치 미입력",
            "date": b.date, "description": desc, "coords": coords}


@router.get("/api/posts")
def list_posts(univ: str = SCHOOL, user=Depends(current_user)):
    with db() as con:
        rows = con.execute(POST_SQL + " where p.univ = ? order by p.id desc", (univ,)).fetchall()
        likes = likes_of(con, [r["id"] for r in rows])
    return [post_out(r, likes) for r in rows]


@router.post("/api/posts")
def create_post(body: PostIn, request: Request, user=Depends(current_user)):
    limit(f"post:{user['id']}", 10, 600, "게시물을 너무 자주 올렸어요. 잠시 후 다시 시도해 주세요.")
    v = clean_post(body)
    img = save_image(body.img)
    with db() as con:
        cur = con.execute("insert into posts(author_id,type,title,category,location,date,description,img,coords,univ)"
                          " values(?,?,?,?,?,?,?,?,?,?)",
                          (user["id"], v["type"], v["title"], v["category"], v["location"], v["date"], v["description"],
                           img, v["coords"], SCHOOL))
        row = get_post(con, cur.lastrowid)
    return post_out(row, {})


@router.patch("/api/posts/{pid}")
def update_post(pid: int, body: PostIn, user=Depends(current_user)):
    v = clean_post(body)
    with db() as con:
        old = own_post(con, pid, user)
    img = save_image(body.img)
    with db() as con:
        con.execute("update posts set type=?, title=?, category=?, location=?, date=?, description=?, img=?, coords=? where id=?",
                    (v["type"], v["title"], v["category"], v["location"], v["date"], v["description"], img, v["coords"], pid))
        if old["img"] != img:
            drop_image(con, old["img"])
        row = get_post(con, pid)
        likes = likes_of(con, [pid])
    return post_out(row, likes)


@router.delete("/api/posts/{pid}")
def delete_post(pid: int, user=Depends(current_user)):
    with db() as con:
        old = own_post(con, pid, user)
        con.execute("delete from posts where id = ?", (pid,))
        drop_image(con, old["img"])
    return {"ok": True}


@router.post("/api/posts/{pid}/status")
def set_status(pid: int, body: StatusIn, user=Depends(current_user)):
    if body.status not in ("active", "resolved"):
        raise err(400, "상태가 올바르지 않아요.")
    with db() as con:
        own_post(con, pid, user)
        helper = None
        if body.status == "resolved" and body.resolved_with:
            helper = user_id_by_nick(con, body.resolved_with)
            if helper is None:
                raise err(400, "가입하지 않은 닉네임이에요.")
            if helper == user["id"]:
                raise err(400, "본인은 고를 수 없어요.")
        con.execute("update posts set status = ?, resolved_with = ? where id = ?", (body.status, helper, pid))
        row = get_post(con, pid)
        likes = likes_of(con, [pid])
    return post_out(row, likes)


@router.post("/api/posts/{pid}/like")
def toggle_like(pid: int, user=Depends(current_user)):
    with db() as con:
        get_post(con, pid)
        if not con.execute("insert or ignore into post_likes(post_id, user_id) values(?,?)", (pid, user["id"])).rowcount:
            con.execute("delete from post_likes where post_id = ? and user_id = ?", (pid, user["id"]))
        return {"likes": likes_of(con, [pid])[pid]}


@router.post("/api/posts/{pid}/view")
def add_view(pid: int, user=Depends(current_user)):
    """한 사람은 게시물마다 한 번만 조회수를 올린다."""
    with db() as con:
        get_post(con, pid)
        if con.execute("insert or ignore into post_views(post_id, user_id) values(?,?)", (pid, user["id"])).rowcount:
            con.execute("update posts set views = views + 1 where id = ?", (pid,))
        return {"views": con.execute("select views from posts where id = ?", (pid,)).fetchone()[0]}


@router.get("/api/posts/{pid}/partners")
def chat_partners(pid: int, user=Depends(current_user)):
    """내 게시물에 채팅을 건 사람들 (해결됨으로 바꿀 때 도와준 사람 고르기)."""
    with db() as con:
        own_post(con, pid, user)
        rows = con.execute("select u.nickname from chat_rooms r join users u on u.id = r.guest_id where r.post_id = ?"
                           " and exists(select 1 from chat_messages m where m.room_id = r.id and m.sender_id = r.guest_id)"
                           " order by r.id", (pid,)).fetchall()
    return [r["nickname"] for r in rows]


# ── 매너 평가 ─────────────────────────────────────────────────────────
class ReviewIn(BaseModel):
    post_id: int
    to_user: str
    good_tags: List[str] = []
    bad_tags: List[str] = []
    comment: Optional[str] = None


REVIEW_SQL = ("select r.*, f.nickname as from_user, t.nickname as to_user from reviews r"
              " join users f on f.id = r.from_id join users t on t.id = r.to_id")


def review_out(r):
    return {"id": r["id"], "post_id": r["post_id"], "from_user": r["from_user"], "to_user": r["to_user"],
            "good_tags": json.loads(r["good_tags"]), "bad_tags": json.loads(r["bad_tags"]),
            "comment": r["comment"], "returned": bool(r["returned"])}


@router.get("/api/reviews")
def list_reviews(user=Depends(current_user)):
    with db() as con:
        return [review_out(r) for r in con.execute(REVIEW_SQL + " order by r.id desc")]


@router.post("/api/reviews")
def create_review(body: ReviewIn, user=Depends(current_user)):
    good = [t.strip()[:30] for t in body.good_tags if t.strip()][:10]
    bad = [t.strip()[:30] for t in body.bad_tags if t.strip()][:10]
    if bool(good) == bool(bad):
        raise err(400, "항목을 하나 이상 골라주세요.")
    with db() as con:
        p = get_post(con, body.post_id)
        if p["status"] != "resolved" or not p["resolved_with"]:
            raise err(400, "해결된 거래에만 평가를 남길 수 있어요.")
        pair = {p["author_id"]: p["resolved_with"], p["resolved_with"]: p["author_id"]}
        to = user_id_by_nick(con, body.to_user)
        if user["id"] not in pair or pair[user["id"]] != to:
            raise err(403, "이 거래의 상대에게만 평가를 남길 수 있어요.")
        finder = p["resolved_with"] if p["type"] == "lost" else p["author_id"]
        try:
            cur = con.execute("insert into reviews(post_id,from_id,to_id,good_tags,bad_tags,comment,returned) values(?,?,?,?,?,?,?)",
                              (p["id"], user["id"], to, json.dumps(good, ensure_ascii=False), json.dumps(bad, ensure_ascii=False),
                               (body.comment or "").strip()[:100] or None, 1 if to == finder else 0))
        except sqlite3.IntegrityError:
            raise err(409, "이미 평가를 남겼어요.")
        return review_out(con.execute(REVIEW_SQL + " where r.id = ?", (cur.lastrowid,)).fetchone())


# ── 1:1 채팅 ──────────────────────────────────────────────────────────
class RoomIn(BaseModel):
    post_id: int


class MsgIn(BaseModel):
    text: str = ""
    img: Optional[str] = None   # 사진 메시지: data:image/…;base64 (서버가 uploads/ 에 저장)


class ReadIn(BaseModel):
    last_id: int


def my_room(con, rid, user):
    r = con.execute("select * from chat_rooms where id = ?", (rid,)).fetchone()
    if not r or user["id"] not in (r["owner_id"], r["guest_id"]):
        raise err(404, "채팅방을 찾을 수 없어요.")
    return r


def side(r, user):
    return "owner" if r["owner_id"] == user["id"] else "guest"


def msg_out(m):
    return {"id": m["id"], "from": m["nickname"], "text": m["body"], "img": m["img"], "created_at": m["created_at"]}


def room_out(con, r, user):
    s = side(r, user)
    other = r["guest_id"] if s == "owner" else r["owner_id"]
    last = con.execute("select m.*, u.nickname from chat_messages m join users u on u.id = m.sender_id"
                       " where m.room_id = ? order by m.id desc limit 1", (r["id"],)).fetchone()
    unread = con.execute("select count(*) from chat_messages where room_id = ? and id > ? and sender_id != ?",
                         (r["id"], r[s + "_read"], user["id"])).fetchone()[0]
    return {"id": r["id"], "post_id": r["post_id"], "role": s,
            "other": con.execute("select nickname from users where id = ?", (other,)).fetchone()[0],
            "last": msg_out(last) if last else None, "unread": unread}


@router.post("/api/chat/rooms")
def open_room(body: RoomIn, user=Depends(current_user)):
    """게시물에 '채팅하기' → (게시물, 글쓴이, 나) 방을 열거나 만든다."""
    with db() as con:
        p = get_post(con, body.post_id)
        if p["author_id"] == user["id"]:
            raise err(400, "내 게시물에는 채팅할 수 없어요")
        con.execute("insert or ignore into chat_rooms(post_id, owner_id, guest_id) values(?,?,?)",
                    (p["id"], p["author_id"], user["id"]))
        r = con.execute("select * from chat_rooms where post_id = ? and guest_id = ?", (p["id"], user["id"])).fetchone()
        con.execute("update chat_rooms set guest_hidden = 0 where id = ?", (r["id"],))
        return room_out(con, r, user)


@router.get("/api/chat/rooms")
def list_rooms(user=Depends(current_user)):
    """내가 글쓴이거나 문의한 사람인 방 중 메시지가 있는 방 (나간 방 제외)."""
    with db() as con:
        rows = con.execute("select r.* from chat_rooms r where ((r.owner_id = ? and r.owner_hidden = 0)"
                           " or (r.guest_id = ? and r.guest_hidden = 0))"
                           " and exists(select 1 from chat_messages m where m.room_id = r.id)"
                           " order by (select max(id) from chat_messages m where m.room_id = r.id) desc",
                           (user["id"], user["id"])).fetchall()
        return [room_out(con, r, user) for r in rows]


@router.get("/api/chat/rooms/{rid}/messages")
def room_messages(rid: int, after: int = 0, user=Depends(current_user)):
    with db() as con:
        my_room(con, rid, user)
        rows = con.execute("select m.*, u.nickname from chat_messages m join users u on u.id = m.sender_id"
                           " where m.room_id = ? and m.id > ? order by m.id limit 500", (rid, after)).fetchall()
    return [msg_out(m) for m in rows]


def sample_reply(con, r, post):
    """샘플 글쓴이에게 보낸 메시지에는 정해 둔 답을 자동으로 보낸다 (시연용)."""
    s = load_samples()
    n = con.execute("select count(*) from chat_messages where room_id = ? and sender_id = ?",
                    (r["id"], r["guest_id"])).fetchone()[0]
    script = s["scripted_replies"].get(post["title"])
    text = (script[n - 1] if n <= len(script) else None) if script else secrets.choice(s["random_replies"])
    if text:
        cur = con.execute("insert into chat_messages(room_id, sender_id, body) values(?,?,?)", (r["id"], r["owner_id"], text))
        # 답장했으니 손님 메시지는 '읽음'
        con.execute("update chat_rooms set owner_read = max(owner_read, ?) where id = ?", (cur.lastrowid, r["id"]))


@router.post("/api/chat/rooms/{rid}/messages")
def send_message(rid: int, body: MsgIn, user=Depends(current_user)):
    text = body.text.strip()[:1000]
    if not text and not body.img:
        raise err(400, "메시지를 입력해 주세요.")
    limit(f"msg:{user['id']}", 30, 60, "메시지를 너무 빨리 보내고 있어요.")
    with db() as con:
        r = my_room(con, rid, user)
        s = side(r, user)
        img = None
        if body.img:
            if not body.img.startswith("data:image/"):
                raise err(400, "사진 형식을 읽을 수 없어요.")
            img = save_image(body.img)
            text = ""
        cur = con.execute("insert into chat_messages(room_id, sender_id, body, img) values(?,?,?,?)",
                          (rid, user["id"], text, img))
        con.execute(f"update chat_rooms set owner_hidden = 0, guest_hidden = 0, {s}_read = ? where id = ?", (cur.lastrowid, rid))
        m = con.execute("select m.*, u.nickname from chat_messages m join users u on u.id = m.sender_id where m.id = ?",
                        (cur.lastrowid,)).fetchone()
        post = con.execute("select title from posts where id = ?", (r["post_id"],)).fetchone()
        owner_sample = con.execute("select is_sample from users where id = ?", (r["owner_id"],)).fetchone()[0]
        if s == "guest" and owner_sample and post:
            sample_reply(con, r, post)
    return msg_out(m)


@router.post("/api/chat/rooms/{rid}/read")
def mark_read(rid: int, body: ReadIn, user=Depends(current_user)):
    with db() as con:
        r = my_room(con, rid, user)
        col = side(r, user) + "_read"
        con.execute(f"update chat_rooms set {col} = max({col}, ?) where id = ?", (body.last_id, rid))
    return {"ok": True}


@router.get("/api/chat/rooms/{rid}/read")
def room_read(rid: int, user=Depends(current_user)):
    """상대가 마지막으로 읽은 메시지 id — 내 메시지의 '전송됨 / 읽음' 표시용."""
    with db() as con:
        r = my_room(con, rid, user)
        other = "guest" if side(r, user) == "owner" else "owner"
        return {"other_read": r[other + "_read"]}


@router.post("/api/chat/rooms/{rid}/leave")
def leave_room(rid: int, user=Depends(current_user)):
    with db() as con:
        r = my_room(con, rid, user)
        con.execute(f"update chat_rooms set {side(r, user)}_hidden = 1 where id = ?", (rid,))
    return {"ok": True}


# ── 고객센터 (문의 접수 → 운영자가 DB 에서 답변) ──────────────────────
INQ_KINDS = {"bug", "inconvenience", "suggestion", "report", "other"}


class InquiryIn(BaseModel):
    kind: str
    body: str
    img: Optional[str] = None   # data:image/… (서버가 uploads/ 에 저장)


def inquiry_out(q):
    status = "answered" if q["reply"] and q["status"] == "open" else q["status"]   # DB 에서 reply 만 적어도 답변 완료로
    return {"id": q["id"], "kind": q["kind"], "body": q["body"], "img": q["img"], "status": status,
            "reply": q["reply"], "replied_at": q["replied_at"], "seen_reply": bool(q["seen_reply"]), "created_at": q["created_at"]}


@router.get("/api/inquiries")
def list_inquiries(user=Depends(current_user)):
    with db() as con:
        return [inquiry_out(q) for q in con.execute("select * from inquiries where user_id = ? order by id desc", (user["id"],))]


@router.post("/api/inquiries")
def create_inquiry(body: InquiryIn, user=Depends(current_user)):
    if body.kind not in INQ_KINDS:
        raise err(400, "문의 유형을 골라 주세요.")
    text = (body.body or "").strip()[:1000]
    if len(text) < 5:
        raise err(400, "내용을 5자 이상 적어 주세요.")
    with db() as con:
        if con.execute("select 1 from inquiries where user_id = ? and created_at > strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 minute')",
                       (user["id"],)).fetchone():
            raise err(429, "문의를 너무 자주 보냈어요. 잠시 후 다시 시도해 주세요.")
        if con.execute("select count(*) from inquiries where user_id = ? and created_at > strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day')",
                       (user["id"],)).fetchone()[0] >= 5:
            raise err(429, "하루에 5건까지 접수할 수 있어요. 내일 다시 시도해 주세요.")
        img = save_image(body.img) if body.img else None
        cur = con.execute("insert into inquiries(user_id, kind, body, img) values(?,?,?,?)", (user["id"], body.kind, text, img))
        return inquiry_out(con.execute("select * from inquiries where id = ?", (cur.lastrowid,)).fetchone())


@router.post("/api/inquiries/{qid}/seen")
def seen_inquiry(qid: int, user=Depends(current_user)):
    with db() as con:
        con.execute("update inquiries set seen_reply = 1 where id = ? and user_id = ?", (qid, user["id"]))
    return {"ok": True}
