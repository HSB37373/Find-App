"""웹 푸시 알림 — 앱을 꺼 둬도 휴대폰·컴퓨터로 알림을 보낸다 (Supabase 운영 모드).

흐름
  1) 앱(설정 › 알림 설정)이 브라우저 푸시 구독을 만들어 /api/push/subscribe 로 보낸다.
     Supabase 로그인 토큰을 같이 보내고, 서버는 Supabase Auth 로 토큰을 확인해 사용자 id 를 얻는다.
     구독·알림 설정(채팅·유사도 매칭·관심 등록·매너 평가 켜고 끄기)은 data/push.db 에 저장한다.
  2) 서버의 백그라운드 스레드가 20초마다 Supabase 에서 새 채팅 메시지·관심 등록·매너 평가·게시물을 읽고
     (서비스 키, 서버 환경변수에만 있음), 받는 사람이 켜 둔 종류만 푸시로 보낸다.
     새 게시물은 앱과 같은 유사도 매칭 코드(index.html 의 AI-MATCH 블록)를 node 로 돌려 짝이 되는 글의 주인에게 보낸다.
필요한 환경변수: SUPABASE_URL, SUPABASE_SERVICE_KEY (~/work/.secrets/supabase_env), VAPID 키 파일 ~/work/.secrets/vapid.json
없으면 푸시만 꺼지고 앱은 그대로 동작한다.
"""
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Body, Header, HTTPException, Request

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("FINDAPP_DATA", BASE / "data"))
DB = DATA / "push.db"
VAPID_FILE = Path(os.environ.get("VAPID_FILE", Path.home() / "work" / ".secrets" / "vapid.json"))
APP_URL = os.environ.get("APP_URL", "https://ahnbi4.suwon.ac.kr:5400/262ac22016103/")
POLL_SEC = int(os.environ.get("PUSH_POLL_SEC", "20"))
KINDS = ("chat", "match", "like", "review")

router = APIRouter()
_lock = threading.Lock()
_started = False
stats = {"sent": 0, "failed": 0, "removed": 0, "last_poll": None, "last_error": None}


def _vapid():
    try:
        return json.loads(VAPID_FILE.read_text())
    except Exception:
        return None


def _sb():
    url, key = os.environ.get("SUPABASE_URL", "").rstrip("/"), os.environ.get("SUPABASE_SERVICE_KEY", "")
    return (url, key) if url and key else (None, None)


def _anon_key():
    k = os.environ.get("SUPABASE_ANON", "")
    if k:
        return k
    try:
        m = re.search(r"var SUPABASE_ANON\s*=\s*'([^']+)'", (BASE / "index.html").read_text(encoding="utf-8"))
        return m.group(1) if m else ""
    except Exception:
        return ""


def enabled():
    return bool(_vapid() and _sb()[0])


# ── 저장소 ──
def _db():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript("""
    create table if not exists subs(endpoint text primary key, user_id text not null, p256dh text not null, auth text not null,
                                    prefs text not null default '{}', created_at real not null);
    create index if not exists subs_user on subs(user_id);
    create table if not exists meta(key text primary key, value text);
    """)
    return c


def _meta_get(c, k, default=None):
    r = c.execute("select value from meta where key=?", (k,)).fetchone()
    return r["value"] if r else default


def _meta_set(c, k, v):
    c.execute("insert or replace into meta(key,value) values(?,?)", (k, str(v)))


def _clean_prefs(p):
    p = p if isinstance(p, dict) else {}
    out = {k: bool(p.get(k, True)) for k in KINDS}
    out["muted"] = [int(x) for x in (p.get("muted") or []) if str(x).isdigit()][:200]
    return out


# ── Supabase ──
def _rest(path, params=None):
    url, key = _sb()
    q = ("?" + urllib.parse.urlencode(params, safe=",.()*:")) if params else ""
    req = urllib.request.Request(f"{url}/rest/v1/{path}{q}", headers={"apikey": key, "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def verify_user(token):
    """Supabase 로그인 토큰 → 사용자 id. 틀리면 None."""
    url, _ = _sb()
    if not url or not token:
        return None
    req = urllib.request.Request(f"{url}/auth/v1/user", headers={"apikey": _anon_key(), "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get("id")
    except Exception:
        return None


_hits = {}


def _rate(request, n=20, window=60):
    """IP당 60초에 20회 (server.py 를 다시 import 하면 CLIP 이 두 번 올라가므로 여기서 따로 센다)"""
    ip = (request.headers.get("x-real-ip") or (request.client.host if request.client else "?")).strip()
    now = time.time()
    q = [t for t in _hits.get(ip, []) if now - t < window]
    if len(q) >= n:
        raise HTTPException(429, "요청이 너무 많아요. 잠시 후 다시 시도해 주세요")
    q.append(now)
    _hits[ip] = q


def _bearer(authorization):
    return authorization[7:] if authorization and authorization.startswith("Bearer ") else ""


# ── API ──
@router.get("/api/push/key")
def push_key():
    v = _vapid()
    return {"enabled": enabled(), "key": v["public_key"] if v else None}


@router.post("/api/push/subscribe")
def push_subscribe(request: Request, payload: dict = Body(...), authorization: str = Header(None)):
    _rate(request)
    uid = verify_user(_bearer(authorization))
    if not uid:
        raise HTTPException(401, "로그인이 필요해요")
    sub = payload.get("subscription") if isinstance(payload, dict) else None
    try:
        ep, keys = sub["endpoint"], sub["keys"]
        p256dh, auth = keys["p256dh"], keys["auth"]
    except Exception:
        raise HTTPException(400, "구독 정보가 올바르지 않아요")
    if not (isinstance(ep, str) and ep.startswith("https://") and len(ep) < 1000):
        raise HTTPException(400, "구독 주소가 올바르지 않아요")
    prefs = json.dumps(_clean_prefs(payload.get("prefs")))
    with _lock, _db() as c:
        c.execute("insert or replace into subs(endpoint,user_id,p256dh,auth,prefs,created_at) values(?,?,?,?,?,?)",
                  (ep, uid, p256dh, auth, prefs, time.time()))
        # 한 사람당 기기 10대까지 (오래된 것부터 정리)
        rows = c.execute("select endpoint from subs where user_id=? order by created_at desc", (uid,)).fetchall()
        for r in rows[10:]:
            c.execute("delete from subs where endpoint=?", (r["endpoint"],))
    start()
    return {"ok": True}


@router.post("/api/push/prefs")
def push_prefs(request: Request, payload: dict = Body(...), authorization: str = Header(None)):
    _rate(request)
    uid = verify_user(_bearer(authorization))
    if not uid:
        raise HTTPException(401, "로그인이 필요해요")
    prefs = json.dumps(_clean_prefs(payload.get("prefs") if isinstance(payload, dict) else None))
    with _lock, _db() as c:
        n = c.execute("update subs set prefs=? where user_id=?", (prefs, uid)).rowcount
    return {"ok": True, "devices": n}


@router.post("/api/push/unsubscribe")
def push_unsubscribe(request: Request, payload: dict = Body(...)):
    _rate(request)
    ep = payload.get("endpoint") if isinstance(payload, dict) else None
    if isinstance(ep, str):
        with _lock, _db() as c:
            c.execute("delete from subs where endpoint=?", (ep,))
    return {"ok": True}


@router.post("/api/push/test")
def push_test(request: Request, authorization: str = Header(None)):
    _rate(request)
    uid = verify_user(_bearer(authorization))
    if not uid:
        raise HTTPException(401, "로그인이 필요해요")
    n = send_to(uid, None, {"title": "찾았대 알림 테스트", "body": "이 기기로 알림이 잘 와요.", "url": APP_URL + "#notif", "tag": "test"})
    return {"ok": True, "sent": n}


# ── 보내기 ──
def send_to(uid, kind, data):
    """uid 의 기기 전부에 보낸다. kind 가 꺼져 있는 기기는 건너뛴다. 보낸 수를 돌려준다."""
    v = _vapid()
    if not v:
        return 0
    from pywebpush import WebPushException, webpush
    with _lock, _db() as c:
        rows = c.execute("select * from subs where user_id=?", (uid,)).fetchall()
    sent = 0
    for r in rows:
        prefs = json.loads(r["prefs"] or "{}")
        if kind and prefs.get(kind) is False:
            continue
        if kind == "match" and data.get("mine") in (prefs.get("muted") or []):
            continue
        try:
            webpush(subscription_info={"endpoint": r["endpoint"], "keys": {"p256dh": r["p256dh"], "auth": r["auth"]}},
                    data=json.dumps({k: data[k] for k in ("title", "body", "url", "tag", "kind") if k in data}, ensure_ascii=False),
                    vapid_private_key=v["private_key"], vapid_claims={"sub": v.get("subject", "mailto:findappusw@gmail.com")},
                    ttl=3600, timeout=10)
            sent += 1
            stats["sent"] += 1
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):  # 사용자가 알림을 끄거나 브라우저가 구독을 버림
                with _lock, _db() as c:
                    c.execute("delete from subs where endpoint=?", (r["endpoint"],))
                stats["removed"] += 1
            else:
                stats["failed"] += 1
                print(f"[push] 실패 {code}: {str(e)[:120]}", flush=True)
        except Exception as e:
            stats["failed"] += 1
            print(f"[push] 실패: {type(e).__name__} {str(e)[:120]}", flush=True)
    return sent


# ── 새 소식 읽기 (20초마다) ──
def _nicks(ids):
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    rows = _rest("profiles", {"select": "id,nickname", "id": f"in.({','.join(ids)})"})
    return {r["id"]: r["nickname"] for r in rows}


def _subscribed_users():
    with _lock, _db() as c:
        return {r["user_id"] for r in c.execute("select distinct user_id from subs")}


def _short(t, n=60):
    t = (t or "").strip().replace("\n", " ")
    return t if len(t) <= n else t[:n - 1] + "…"


def _post_for_match(p, nick):
    return {"id": p["id"], "type": p["type"], "title": p["title"], "category": p["category"], "location": p["location"],
            "date": str(p["date"])[:10], "desc": p.get("description") or "", "status": p["status"], "img": p.get("img"),
            "coords": p.get("coords"), "author": nick.get(p["author_id"], p["author_id"]), "author_id": p["author_id"]}


def _run_match(fresh, posts):
    try:
        out = subprocess.run(["node", str(BASE / "push_match.js")], input=json.dumps({"fresh": fresh, "posts": posts}),
                             capture_output=True, text=True, timeout=30)
        return json.loads(out.stdout or "[]")
    except Exception as e:
        print(f"[push] 매칭 실패: {e}", flush=True)
        return []


def poll_once():
    users = _subscribed_users()
    with _lock, _db() as c:
        cur = {k: _meta_get(c, k) for k in ("chat_id", "review_id", "post_id", "like_ts")}
    first = any(v is None for v in cur.values())
    if first:  # 처음에는 지금까지 있던 것으로 알림을 쏟지 않는다
        def mx(t, col):
            r = _rest(t, {"select": col, "order": f"{col}.desc", "limit": "1"})
            return r[0][col] if r else 0
        cur = {"chat_id": mx("chat_messages", "id"), "review_id": mx("reviews", "id"), "post_id": mx("posts", "id"),
               "like_ts": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())}
        with _lock, _db() as c:
            for k, v in cur.items():
                _meta_set(c, k, v)
        return
    new = dict(cur)
    # 1) 1:1 채팅
    msgs = _rest("chat_messages", {"select": "id,room_id,sender_id,body,img", "id": f"gt.{cur['chat_id']}", "order": "id.asc", "limit": "200"})
    if msgs:
        new["chat_id"] = msgs[-1]["id"]
        rooms = {r["id"]: r for r in _rest("chat_rooms", {"select": "id,post_id,owner_id,guest_id",
                                                         "id": f"in.({','.join(str(m['room_id']) for m in msgs)})"})}
        nick = _nicks([m["sender_id"] for m in msgs])
        for m in msgs:
            room = rooms.get(m["room_id"])
            if not room:
                continue
            to = room["guest_id"] if m["sender_id"] == room["owner_id"] else room["owner_id"]
            if to in users:
                send_to(to, "chat", {"title": f"@{nick.get(m['sender_id'], '상대')} 님의 메시지", "body": _short(m["body"]) or "사진을 보냈어요",
                                     "url": f"{APP_URL}#chat={m['room_id']}", "tag": f"chat-{m['room_id']}", "kind": "chat"})
    # 2) 매너 평가
    revs = _rest("reviews", {"select": "id,post_id,from_id,to_id,good_tags,comment", "id": f"gt.{cur['review_id']}", "order": "id.asc", "limit": "100"})
    if revs:
        new["review_id"] = revs[-1]["id"]
        nick = _nicks([r["from_id"] for r in revs])
        for r in revs:
            if r["to_id"] in users:
                send_to(r["to_id"], "review", {"title": "새 매너 평가가 도착했어요", "body": f"@{nick.get(r['from_id'], '상대')} 님이 평가를 남겼어요"
                                               + (f": {_short(', '.join(r.get('good_tags') or []), 40)}" if r.get("good_tags") else ""),
                                               "url": f"{APP_URL}#notif", "tag": f"review-{r['id']}", "kind": "review"})
    # 3) 관심 등록 (좋아요)
    likes = _rest("post_likes", {"select": "post_id,user_id,created_at", "created_at": f"gt.{cur['like_ts']}", "order": "created_at.asc", "limit": "200"})
    if likes:
        new["like_ts"] = likes[-1]["created_at"]
        posts = {p["id"]: p for p in _rest("posts", {"select": "id,author_id,title", "id": f"in.({','.join(str(l['post_id']) for l in likes)})"})}
        nick = _nicks([l["user_id"] for l in likes])
        for l in likes:
            p = posts.get(l["post_id"])
            if p and p["author_id"] != l["user_id"] and p["author_id"] in users:
                send_to(p["author_id"], "like", {"title": "내 글에 관심 등록", "body": f"@{nick.get(l['user_id'], '누군가')} 님이 ‘{_short(p['title'], 30)}’에 관심을 표시했어요",
                                                 "url": f"{APP_URL}#post={p['id']}", "tag": f"like-{p['id']}", "kind": "like"})
    # 4) 새 게시물 → 유사도 매칭
    fresh = _rest("posts", {"select": "*", "id": f"gt.{cur['post_id']}", "order": "id.asc", "limit": "50"})
    if fresh:
        new["post_id"] = fresh[-1]["id"]
        if users:
            others = _rest("posts", {"select": "*", "status": "eq.active", "author_id": f"in.({','.join(users)})", "limit": "500"})
            if others:
                nick = _nicks([p["author_id"] for p in fresh + others])
                hits = _run_match([_post_for_match(p, nick) for p in fresh if p["status"] == "active"],
                                  [_post_for_match(p, nick) for p in others])
                for h in hits:
                    lost = h["mineType"] == "lost"
                    send_to(h["to"], "match", {"title": "비슷한 " + ("습득물" if lost else "분실 글") + "이 올라왔어요",
                                               "body": f"내 글 ‘{_short(h['mineTitle'], 24)}’과 비슷한 글: {_short(h['targetTitle'], 30)} (유사도 {h['score']})",
                                               "url": f"{APP_URL}#post={h['target']}", "tag": f"match-{h['mine']}-{h['target']}",
                                               "kind": "match", "mine": h["mine"]})
    with _lock, _db() as c:
        for k, v in new.items():
            if v != cur[k]:
                _meta_set(c, k, v)


def _loop():
    while True:
        try:
            if enabled():
                poll_once()
                stats["last_poll"] = time.strftime("%H:%M:%S")
                stats["last_error"] = None
        except Exception as e:
            stats["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"[push] 확인 실패: {stats['last_error']}", flush=True)
        time.sleep(POLL_SEC)


def start():
    global _started
    if _started or not enabled():
        return
    _started = True
    threading.Thread(target=_loop, name="push-poller", daemon=True).start()
    print("[push] 알림 확인 시작", flush=True)
