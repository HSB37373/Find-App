"""찾았대 서버 — index.html 서빙 + 사진 분석 API + DB API(회원·게시판·채팅, backend.py).

흐름: 입구 검사(크기·형식·호출 횟수) → CLIP 분류(항상, 예비용) → [선택] Cloudflare Workers AI 로
물건 이름·카테고리·설명 생성 → 검증 → 실패하면 CLIP + 템플릿 문장으로 대체.

실행: uvicorn server:app --host 0.0.0.0 --port 6000
앱은 상대경로 'api/analyze' 로 호출한다 (공개 주소의 /<아이디> 접두어는 서버에 전달되지 않음).

Workers AI 를 켜려면 서버를 띄우는 셸에 환경변수를 넣는다 (코드·저장소에 키를 넣지 말 것):
    export CF_ACCOUNT_ID=...   export CF_API_TOKEN=...   [export CF_MODEL=@cf/mistralai/mistral-small-3.1-24b-instruct]
(llama-3.2-11b-vision 은 Meta 라이선스 동의 전에는 403 이 난다.)

보안(입구 검사) — 같은 실습 서버 도메인을 13개 팀이 경로만 다르게 쓰므로 "우리 페이지에서 온 요청"만 받는다:
    ALLOWED_HOSTS  허용 도메인(쉼표, 기본 ahnbi4.suwon.ac.kr:5400,localhost:6000)
    APP_PREFIX     Referer 경로 접두어(기본 /$JUPYTERHUB_USER/). 다른 팀 경로에서 온 호출은 403
    CF_DAILY_CAP   Workers AI 하루 호출 상한(기본 300). 넘으면 CLIP+템플릿으로만 답한다
    CSP=off        콘텐츠 보안 정책 헤더 끄기(문제 확인용)
차단 집계는 /api/health 의 guards 에서 본다.
"""
import base64
import colorsys
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import torch
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from urllib.parse import urlsplit
from PIL import Image, ImageOps, UnidentifiedImageError
from transformers import CLIPModel, CLIPProcessor

import backend
import push

BASE = Path(__file__).resolve().parent
STATIC_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".webmanifest"}  # 앱이 쓰는 이미지·아이콘·매니페스트만 내보낸다
import mimetypes; mimetypes.add_type("application/manifest+json", ".webmanifest")
MODEL_ID = "openai/clip-vit-base-patch32"
MAX_BYTES = 8 * 1024 * 1024  # 업로드 사진 최대 8MB
RATE_LIMIT, RATE_WINDOW = 20, 60  # IP당 60초에 20회
CF_TIMEOUT = 10  # Workers AI 응답 대기 상한(초)
CF_DAILY_CAP = int(os.environ.get("CF_DAILY_CAP", "300"))  # Workers AI 하루 상한(남용·과금 보호)
EMB_MODEL = os.environ.get("CF_EMBED_MODEL", "@cf/google/embeddinggemma-2")  # 사진 유사도용 멀티모달 임베딩(사진·글을 같은 벡터 공간에)
EMB_DAILY_CAP = int(os.environ.get("EMB_DAILY_CAP", "3000"))  # 임베딩 호출 하루 상한(장당 약 0.04 뉴런, 무료 한도 1만 뉴런/일)
EMB_MAX_CANDS = 10            # 한 번에 비교할 후보 사진 수
EMB_FETCH_BYTES = 6 * 1024 * 1024  # 후보 사진 내려받기 상한
ALLOWED_HOSTS = {h.strip() for h in os.environ.get("ALLOWED_HOSTS", "ahnbi4.suwon.ac.kr:5400,localhost:6000,127.0.0.1:6000").split(",") if h.strip()}
APP_PREFIX = os.environ.get("APP_PREFIX") or (f"/{os.environ['JUPYTERHUB_USER']}/" if os.environ.get("JUPYTERHUB_USER") else "")
CSP = ("default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; "
       "script-src 'self' 'unsafe-inline' https://unpkg.com https://cdn.jsdelivr.net https://dapi.kakao.com https://*.daumcdn.net https://*.kakaocdn.net "
       "https://oapi.map.naver.com https://*.map.naver.com https://*.map.naver.net https://*.pstatic.net; "
       "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com; font-src 'self' data: https://fonts.gstatic.com; "
       "img-src 'self' data: blob: https:; connect-src 'self' https: wss:; worker-src 'self' blob:")
Image.MAX_IMAGE_PIXELS = 50_000_000

# 우리 카테고리 -> 세부 사물 (영어 라벨, 한국어 이름). 세부 라벨 확률을 카테고리별로 합산한다.
LABELS = {
    "전자기기": {"smartphone": "스마트폰", "laptop computer": "노트북", "earbuds": "이어폰", "tablet": "태블릿", "computer mouse": "마우스",
                "keyboard": "키보드", "remote control": "리모컨", "charger": "충전기", "headphones": "헤드폰", "smartwatch": "스마트워치"},
    "가방/지갑": {"backpack": "백팩", "handbag": "핸드백", "wallet": "지갑", "suitcase": "캐리어", "purse": "파우치", "tote bag": "에코백", "card holder": "카드지갑"},
    "카드/신분증": {"credit card": "카드", "student ID card": "학생증", "ID card": "신분증", "transit card": "교통카드",
                 "driver's license": "운전면허증"},
    "의류": {"jacket": "재킷", "hoodie": "후드티", "scarf": "목도리", "hat": "모자", "glove": "장갑", "necktie": "넥타이", "t-shirt": "티셔츠", "shoe": "신발", "sweater": "스웨터"},
    "문구류": {"notebook": "노트", "book": "책", "pen": "펜", "pencil case": "필통", "scissors": "가위", "ruler": "자", "folder": "파일", "textbook": "교재"},
    "스포츠용품": {"ball": "공", "tennis racket": "테니스 라켓", "baseball glove": "야구 글러브", "baseball bat": "야구 방망이", "frisbee": "프리스비",
                "skateboard": "스케이트보드", "sports equipment": "운동용품", "water bottle for gym": "운동용 물통"},
    "기타": {"umbrella": "우산", "cup": "컵", "bottle": "병", "key": "열쇠", "clock": "시계", "vase": "화병", "stuffed toy": "인형", "tumbler": "텀블러", "keychain": "키링"},
}
CATS = list(LABELS)
NAMES = [n for c in CATS for n in LABELS[c]]
KO = {n: ko for c in CATS for n, ko in LABELS[c].items()}
OWNER = torch.tensor([i for i, c in enumerate(CATS) for _ in LABELS[c]])

state = {}
gpu_lock = threading.Lock()
hits = defaultdict(deque)  # IP -> 최근 호출 시각
guards = defaultdict(int)  # 차단·대체 집계 (origin, rate, size, bad_image, cf_cap) — /api/health 에 노출
cf_day = {"date": "", "n": 0}  # Workers AI 하루 호출 수
emb_day = {"date": "", "n": 0}  # 임베딩 하루 호출 수


@asynccontextmanager
async def lifespan(app):
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if dev == "cuda" else torch.float32
    model = CLIPModel.from_pretrained(MODEL_ID, torch_dtype=dtype).to(dev).eval()
    proc = CLIPProcessor.from_pretrained(MODEL_ID)
    with torch.no_grad():
        tin = proc(text=[f"a photo of a {n}" for n in NAMES], return_tensors="pt", padding=True).to(dev)
        tf = model.get_text_features(**tin)
        tf = tf / tf.norm(dim=-1, keepdim=True)
    state.update(model=model, proc=proc, tf=tf, dev=dev, dtype=dtype)
    backend.init_db()  # SQLite 테이블 준비 + 처음 한 번 샘플 데이터
    push.start()  # 웹 푸시 알림 확인 스레드 (Supabase 서비스 키·VAPID 키가 있을 때만)
    yield
    state.clear()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)  # API 문서 자동 노출 끔


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """모든 응답에 보안 헤더. 클릭재킹(frame-ancestors/X-Frame-Options)·MIME 스니핑·외부 스크립트 삽입(CSP)을 막는다."""
    if request.url.path.startswith("/api/") and request.url.path != "/api/health":
        try:
            check_origin(request)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "strict-origin-when-cross-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self), payment=()"
    if os.environ.get("CSP", "on") != "off":
        h["Content-Security-Policy"] = CSP
    if request.url.path.startswith("/api/"):
        h["Cache-Control"] = "no-store"
    return resp


def client_ip(request: Request):
    """공개 주소의 프록시가 덮어쓰는 X-Real-IP 를 우선 쓴다. X-Forwarded-For 첫 값은 접속자가 마음대로 넣을 수 있어 호출 제한을 우회당한다."""
    return ((request.headers.get("x-real-ip") or "").strip()
            or (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
            or (request.client.host if request.client else "?"))


def check_origin(request: Request):
    """브라우저가 붙이는 Origin/Referer 로 '우리 페이지에서 온 요청'만 받는다.
    같은 도메인을 여러 팀이 쓰므로 호스트뿐 아니라 경로 접두어(/아이디/)까지 본다. 헤더는 위조할 수 있지만
    다른 팀 페이지의 스크립트가 우리 API 를 몰래 쓰는 것과 단순 스크립트 호출은 막힌다."""
    ref = request.headers.get("referer") or ""
    origin = request.headers.get("origin") or ""
    src = ref or origin
    if not src:
        guards["origin"] += 1
        raise HTTPException(403, "찾았대 앱 화면에서만 사용할 수 있어요")
    u = urlsplit(src)
    if u.netloc not in ALLOWED_HOSTS:
        guards["origin"] += 1
        print(f"출처 차단 host={u.netloc} ip={client_ip(request)}")
        raise HTTPException(403, "허용되지 않은 출처입니다")
    if APP_PREFIX and ref and not u.path.startswith(APP_PREFIX):
        guards["origin"] += 1
        print(f"출처 차단 path={u.path} ip={client_ip(request)}")
        raise HTTPException(403, "다른 페이지에서는 이 기능을 쓸 수 없어요")


def cf_budget_ok():
    """Workers AI 하루 상한. 날짜가 바뀌면 0부터."""
    today = time.strftime("%Y-%m-%d")
    if cf_day["date"] != today:
        cf_day.update(date=today, n=0)
    if cf_day["n"] >= CF_DAILY_CAP:
        guards["cf_cap"] += 1
        return False
    cf_day["n"] += 1
    return True


def cf_enabled():
    return bool(os.environ.get("CF_ACCOUNT_ID") and os.environ.get("CF_API_TOKEN"))


@app.get("/")
def index():
    return FileResponse(BASE / "index.html", headers={"Cache-Control": "no-cache"})  # 수정이 바로 반영되게(브라우저가 매번 서버에 확인)


@app.get("/api/health")
def health():
    return {"ok": bool(state), "device": state.get("dev"), "model": MODEL_ID, "workers_ai": cf_enabled(), "mail": backend.mail_provider(),
            "guards": dict(guards), "push": {"enabled": push.enabled(), **push.stats}, "cf_today": cf_day["n"], "cf_daily_cap": CF_DAILY_CAP, "embed_today": emb_day["n"], "embed_model": EMB_MODEL,
            "allowed_hosts": sorted(ALLOWED_HOSTS), "app_prefix": APP_PREFIX}


def check_rate(request: Request):
    ip = client_ip(request)
    q, now = hits[ip], time.time()
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        guards["rate"] += 1
        print(f"호출 제한 ip={ip}")
        raise HTTPException(429, "요청이 너무 많아요. 잠시 후 다시 시도해주세요")
    q.append(now)


def clip_classify(img):
    with gpu_lock, torch.no_grad():
        px = state["proc"](images=img, return_tensors="pt")["pixel_values"].to(state["dev"], state["dtype"])
        f = state["model"].get_image_features(pixel_values=px)
        f = f / f.norm(dim=-1, keepdim=True)
        prob = (100 * f @ state["tf"].T).softmax(-1)[0].float().cpu()
    cat_prob = torch.zeros(len(CATS)).index_add_(0, OWNER, prob)
    best = int(cat_prob.argmax())
    return CATS[best], float(cat_prob[best]), NAMES[int(prob.argmax())], {c: round(float(p), 3) for c, p in zip(CATS, cat_prob)}


def dominant_color(img):
    """사진 가운데 영역의 대표 색을 한국어 색 이름으로."""
    w, h = img.size
    c = img.crop((int(w * .2), int(h * .2), int(w * .8), int(h * .8))).resize((40, 40))
    votes = defaultdict(int)
    for r, g, b in c.getdata():
        hh, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        hd = hh * 360
        if v < 0.2:
            n = "검정색"
        elif s < 0.12:
            n = "흰색" if v > 0.85 else "회색"
        elif hd < 15 or hd >= 345:
            n = "빨간색"
        elif hd < 40:
            n = "갈색" if v < 0.55 else "주황색"
        elif hd < 70:
            n = "노란색"
        elif hd < 170:
            n = "초록색"
        elif hd < 260:
            n = "파란색"
        elif hd < 300:
            n = "보라색"
        else:
            n = "분홍색"
        votes[n] += 1
    return max(votes, key=votes.get)


def template_thing(category, conf, obj_en, color):
    """Workers AI 를 못 쓸 때의 물품명: CLIP 라벨의 한국어 이름 + 대표 색."""
    thing = KO.get(obj_en, "물건") if conf >= 0.5 else f"{category} 물품"
    return f"{color} {thing}"


def workers_ai(img):
    """Cloudflare Workers AI(OpenAI 호환 엔드포인트)로 습득물의 물품명·카테고리·대략적 특징 생성. 실패하면 None."""
    if not cf_enabled():
        return None
    acct, token = os.environ["CF_ACCOUNT_ID"], os.environ["CF_API_TOKEN"]
    model = os.environ.get("CF_MODEL", "@cf/mistralai/mistral-small-3.1-24b-instruct")
    small = img.copy()
    small.thumbnail((768, 768))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    prompt = (
        "대학교 분실물 게시판에 올릴 습득물 사진이다. 사진 가운데에서 가장 크게 보이는 물건 하나만 보라. "
        "배경이나 주변의 다른 물건은 무시하라. JSON 한 개만 출력하고 다른 말은 쓰지 마라.\n"
        '{"name": "색을 포함한 물건 이름(한국어, 20자 이내). 로고·모양으로 브랜드나 제품명을 확실히 알 수 있으면 '
        '제품명으로 구체적으로 써라. 에어팟·갤럭시 버즈·아이폰·갤럭시 휴대폰·애플워치처럼 모양만으로 알아볼 수 있는 대표 제품은 '
        '제품명을 쓴다(예: 흰색 에어팟, 베이지색 갤럭시 버즈, 은색 아이폰). 알아볼 수 없으면 일반 이름(예: 검정색 백팩, 흰색 보조배터리)", '
        '"category": "' + "|".join(CATS) + '" 중 하나(아래 기준), '
        '"feature": "대략적인 특징 한 가지를 짧은 합쇼체 한 문장으로(예: 앞주머니에 작은 키링이 달려 있습니다.), 없으면 빈 문자열"}\n'
        "카테고리 기준: 전자기기=휴대폰·이어폰·충전기·노트북·태블릿·보조배터리, "
        "가방/지갑=가방·지갑·카드지갑·파우치, 카드/신분증=카드 한 장(신용·체크·교통카드)·학생증·신분증(지갑 없이 카드만 보이면 여기), "
        "의류=옷·모자·장갑·목도리·신발, 문구류=책·노트·필기구·필통·가위·자, 스포츠용품=공·라켓·운동용품, "
        "기타=우산·텀블러·열쇠·키링·인형 등 그 밖의 물건.\n"
        "규칙: 사진에서 확실히 보이는 것만 써라. 추측하지 마라. 제품명도 확실할 때만 쓰고, 세대·버전·프로/일반처럼 사진으로 구분하기 어려운 것은 추측해서 붙이지 마라. 없는 것(예: 흠집이 없다)은 쓰지 마라. "
        "주인 확인에 쓸 결정적 특징(이름·학번·번호·글자 내용·안에 든 물건)과 개인정보는 절대 쓰지 마라. 카드/신분증은 카드에 적힌 글자·카드사·로고 내용 없이 색과 모양만 써라."
    )
    body = json.dumps({
        "model": model, "max_tokens": 200, "temperature": 0,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
    }).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=CF_TIMEOUT) as r:
            text = json.load(r)["choices"][0]["message"]["content"]
        m = re.search(r"\{.*\}", text, re.S)
        j = json.loads(m.group(0))
        name = str(j.get("name", "")).strip()[:20]
        feat = str(j.get("feature", "")).strip()[:80]
        cat = str(j.get("category", "")).strip()
        if not name:
            return None
        # 카드·학생증은 적힌 글자·로고가 곧 본인 확인 정보라 특징 문장에서 뺀다 (프롬프트로 막아도 가끔 새어 나옴)
        if cat == "카드/신분증" and re.search(r"[A-Za-z0-9]|로고|글자|문구|이름|번호|카드사", feat):
            feat = ""
        if feat and not feat.endswith((".", "!", "?")):
            feat += "."
        return {"name": name, "feature": feat, "category": cat if cat in CATS else None}
    except Exception as e:  # 시간 초과·한도 초과·형식 오류 모두 대체 경로로
        print("workers_ai 실패:", type(e).__name__, str(e)[:120])
        return None


@app.post("/api/analyze")
def analyze(request: Request, file: UploadFile = File(...), kind: str = Form("found")):
    """습득물(found): 카테고리 + 물품명(thing)·대략적 특징(feature) — 설명 문장은 앱이 날짜·시간대·장소와 합쳐 만든다.
    분실물(lost): 카테고리만 (Workers AI 를 호출하지 않는다)."""
    check_origin(request)
    check_rate(request)
    kind = "lost" if kind == "lost" else "found"
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        guards["size"] += 1
        raise HTTPException(413, "사진이 너무 큽니다 (최대 8MB)")
    try:
        # 휴대폰 사진의 EXIF 회전 정보를 반영해 똑바로 세운다 (앱이 줄여 보내지 못한 원본 대비)
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        guards["bad_image"] += 1
        raise HTTPException(400, "이미지 파일을 읽을 수 없습니다")

    clip_cat, conf, obj, scores = clip_classify(img)  # 예비용으로 항상 실행
    out = {
        "kind": kind, "category": clip_cat, "confidence": round(conf, 3), "clip_category": clip_cat,
        "agree": True, "source": "clip", "scores": {c: round(p, 3) for c, p in scores.items()},
    }
    if kind == "lost":
        return out

    thing, feature, out["source"] = template_thing(clip_cat, conf, obj, dominant_color(img)), "", "template"
    ai = workers_ai(img) if cf_budget_ok() else None
    if ai:
        thing, feature, out["source"] = ai["name"], ai["feature"], "workers-ai"
        if ai["category"]:
            out["category"] = ai["category"]
            # CLIP이 확신하는데 판단이 다르면 사용자에게 확인을 요청한다 (배경 물건을 잡는 경우 등)
            out["agree"] = not (conf >= 0.8 and clip_cat != ai["category"])
    out.update(thing=thing, feature=feature, name=f"{thing} 습득")
    return out


# ── 사진 유사도 (Workers AI 멀티모달 임베딩) ─────────────────────────────────────────────
# 앱의 유사도 매칭이 글로 고른 후보(최대 10개)의 사진을 내 글의 사진(또는 글)과 비교해 코사인 유사도를 돌려준다.
# 사진 벡터는 주소별로 SQLite(data/imgvec.db)에 캐시해 같은 사진은 한 번만 보낸다. 측정(원석 테스트셋 49장):
# 사진↔사진 정답 1위 9/10, 글(한국어)→사진 6/10 — 글→사진은 보조 신호로만 쓴다(앱에서 비중 10%).
EMB_DB = backend.DATA / "imgvec.db"
_emb_lock = threading.Lock()
_emb_pool = ThreadPoolExecutor(max_workers=4)
SUPABASE_PUBLIC_RE = re.compile(r"^https://[a-z0-9-]+\.supabase\.co/storage/v1/object/public/[A-Za-z0-9._/%-]+$")


def _emb_db():
    conn = sqlite3.connect(EMB_DB, check_same_thread=False)
    conn.execute("create table if not exists vec (key text primary key, vec text not null, created_at real not null)")
    return conn


def emb_cache_get(key):
    with _emb_lock, _emb_db() as c:
        row = c.execute("select vec from vec where key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def emb_cache_put(key, vec):
    with _emb_lock, _emb_db() as c:
        c.execute("insert or replace into vec (key, vec, created_at) values (?,?,?)", (key, json.dumps(vec), time.time()))


def emb_budget_ok():
    today = time.strftime("%Y-%m-%d")
    if emb_day["date"] != today:
        emb_day.update(date=today, n=0)
    if emb_day["n"] >= EMB_DAILY_CAP:
        guards["emb_cap"] += 1
        return False
    emb_day["n"] += 1
    return True


def emb_call(body):
    """Workers AI 임베딩 호출 → 벡터 목록. 실패하면 None."""
    if not cf_enabled() or not emb_budget_ok():
        return None
    acct, token = os.environ["CF_ACCOUNT_ID"], os.environ["CF_API_TOKEN"]
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{EMB_MODEL}", data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=CF_TIMEOUT) as r:
            data = json.load(r)["result"]["data"]
        return [d["embedding"] for d in data]
    except Exception as e:  # 네트워크·한도·형식 오류 모두 "사진 비교 없음"으로 조용히 넘어간다
        guards["emb_fail"] += 1
        print(f"임베딩 실패: {type(e).__name__}: {str(e)[:120]}")
        return None


def emb_image_vec(img):
    small = img.copy()
    small.thumbnail((512, 512))
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    du = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    v = emb_call({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": du}}]}]})
    return v[0] if v else None


def emb_text_vec(text):
    key = "txt:" + EMB_MODEL + ":" + hashlib.sha256(text.encode()).hexdigest()
    v = emb_cache_get(key)
    if v is None:
        out = emb_call({"input": ["task: search result | query: " + text]})
        v = out[0] if out else None
        if v:
            emb_cache_put(key, v)
    return v


def load_image_ref(ref, allow_data):
    """사진 참조 → PIL 이미지. 허용: 우리 서버의 images/·uploads/ 파일, Supabase 공개 Storage 주소, (내 글 사진만) data: URL."""
    try:
        if ref.startswith("data:image/"):
            if not allow_data:
                return None
            raw = base64.b64decode(ref.split(",", 1)[1], validate=False)
            if len(raw) > MAX_BYTES:
                return None
            return ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        if backend.KEEP_IMG_RE.match(ref):
            folder, name = ref.split("/", 1)
            p = (backend.UPLOADS / name) if folder == "uploads" else (BASE / "images" / name)
            return ImageOps.exif_transpose(Image.open(p)).convert("RGB") if p.is_file() else None
        if SUPABASE_PUBLIC_RE.match(ref):
            req = urllib.request.Request(ref, headers={"User-Agent": "findapp-match/1.0"})
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read(EMB_FETCH_BYTES + 1)
            if len(raw) > EMB_FETCH_BYTES:
                return None
            return ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    except Exception as e:
        print(f"사진 읽기 실패: {type(e).__name__} {ref[:60]}")
    return None


def image_ref_vec(ref, allow_data=False):
    """사진 참조의 임베딩(캐시 우선). data: URL 은 내용 해시로 캐시한다."""
    if ref.startswith("data:image/"):
        key = "img:" + EMB_MODEL + ":" + hashlib.sha256(ref.encode()).hexdigest()
    else:
        key = "img:" + EMB_MODEL + ":" + hashlib.sha256(ref.encode()).hexdigest()
    v = emb_cache_get(key)
    if v is not None:
        return v, True
    img = load_image_ref(ref, allow_data)
    if img is None:
        return None, False
    v = emb_image_vec(img)
    if v:
        emb_cache_put(key, v)
    return v, False


def _cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return num / (na * nb) if na and nb else 0.0


@app.post("/api/match/images")
def match_images(request: Request, payload: dict = Body(...)):
    """내 글(사진 또는 글)과 후보 글 사진들의 유사도. 응답 sims[i].sim 은 코사인(0~1), 못 구하면 null.
    mode: 'img'(사진↔사진) 또는 'txt'(글→사진). Workers AI 를 못 쓰면 available=false."""
    check_origin(request)
    check_rate(request)
    q = payload.get("query") if isinstance(payload, dict) else None
    cands = payload.get("candidates") if isinstance(payload, dict) else None
    if not isinstance(q, dict) or not isinstance(cands, list) or len(cands) > EMB_MAX_CANDS:
        raise HTTPException(400, "요청 형식이 올바르지 않습니다")
    clean = []
    for c in cands:
        if isinstance(c, dict) and isinstance(c.get("img"), str) and 0 < len(c["img"]) <= 600:
            clean.append({"id": c.get("id"), "img": c["img"]})
    if not cf_enabled():
        return {"available": False, "reason": "no-workers-ai"}
    qimg, qtxt = q.get("img"), q.get("text")
    if isinstance(qimg, str) and qimg and len(qimg) <= MAX_BYTES * 2:
        qv, _ = image_ref_vec(qimg, allow_data=True)
        mode = "img"
    elif isinstance(qtxt, str) and qtxt.strip():
        qv = emb_text_vec(qtxt.strip()[:500])
        mode = "txt"
    else:
        raise HTTPException(400, "비교할 사진이나 글이 없습니다")
    if qv is None:
        return {"available": False, "reason": "query-embedding-failed"}
    results = list(_emb_pool.map(lambda c: image_ref_vec(c["img"]), clean))
    sims = [{"id": c["id"], "sim": (round(_cos(qv, v), 4) if v else None)} for c, (v, _) in zip(clean, results)]
    return {"available": True, "mode": mode, "sims": sims, "cached": sum(1 for _, hit in results if hit)}


app.include_router(backend.router)  # 맨 아래 정적 파일 라우트보다 먼저 등록돼야 함
app.include_router(push.router)


@app.get("/sw.js")
def service_worker():
    """푸시 알림용 서비스 워커. 앱과 같은 경로(/아이디/)에서 제공해야 그 범위의 페이지를 맡는다."""
    return FileResponse(BASE / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/{path:path}")
def static_file(path: str):
    """로고·샘플 사진 같은 이미지 파일만 내보낸다 (server.py, .git, 문서 등은 404). 반드시 맨 마지막 라우트."""
    p = (BASE / path).resolve()
    if (p.suffix.lower() not in STATIC_EXT or BASE not in p.parents or not p.is_file()
            or any(part.startswith(".") for part in p.relative_to(BASE).parts)):
        raise HTTPException(404)
    return FileResponse(p)
