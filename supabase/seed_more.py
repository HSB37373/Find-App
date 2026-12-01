"""Supabase 에 시연용 더미 게시물을 더 넣는다 (샘플 작성자 7명 명의, 최근 3주 날짜, 사진은 Storage post-images 에 올림).

실행(서버에서):  set -a; . ~/work/.secrets/supabase_env; set +a; python3 supabase/seed_more.py        # 넣기
                python3 supabase/seed_more.py --undo                                                  # 이 스크립트가 넣은 것만 지우기
필요 환경변수: SUPABASE_URL, SUPABASE_SERVICE_KEY (service_role — 서버 파일에만, 저장소·index.html 에 절대 금지)
넣은 행 id 는 data/supabase_seed_log.json 에 적어 두고 --undo 때 그 목록만 지운다.
"""
import json, os, random, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

URL = os.environ["SUPABASE_URL"].rstrip("/"); KEY = os.environ["SUPABASE_SERVICE_KEY"]
BASE = Path(__file__).resolve().parent.parent
LOG = BASE / "data" / "supabase_seed_log.json"
IMG = BASE / "images"
A = {n: f"5a3b1e00-0000-4000-8000-00000000000{i}" for i, n in enumerate(
    ["kim_sw", "inchang_helper", "park_2023", "lee_campus", "choi_yun", "shin_helper", "jung_h"], 1)}
random.seed(20261201)


def api(method, path, body=None, prefer="return=representation", raw=False, ctype="application/json"):
    h = {"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": ctype}
    if prefer: h["Prefer"] = prefer
    data = body if raw else (None if body is None else json.dumps(body, ensure_ascii=False).encode())
    req = urllib.request.Request(URL + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            t = r.read()
            return r.status, (json.loads(t) if t and r.headers.get("content-type", "").startswith("application/json") else t)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def ago(days, hour=None):
    d = datetime.now(timezone.utc) - timedelta(days=days)
    return d.replace(hour=hour if hour is not None else d.hour, minute=random.randint(0, 59)).isoformat()


# 캠퍼스 건물 (좌표는 캠퍼스 중심 근처 어림값 — 앱이 '수원대학교 ○○' 주소를 카카오 장소 검색으로 바로잡아 표시)
B = {
    "미래혁신관": (37.2104, 126.9771), "글로벌경상관": (37.2095, 126.9748), "공학관": (37.2112, 126.9742),
    "중앙도서관": (37.2108, 126.9760), "학생회관": (37.2089, 126.9779), "체육관": (37.2122, 126.9765),
    "본관": (37.2098, 126.9770), "아마랜스홀": (37.2093, 126.9790), "생활관": (37.2130, 126.9745),
}
def co(b, detail): lat, lng = B[b]; return {"lat": lat, "lng": lng, "addr": f"수원대학교 {b}", "detail": detail}

# (작성자, 유형, 제목, 카테고리, 장소, 며칠 전, 설명, 사진파일|None, 건물, 상세, 상태, 해결도우미)
POSTS = [
    ("park_2023", "found", "검정 가죽 반지갑 습득", "가방/지갑", "미래혁신관 2층 자판기 옆", 1, "자판기 옆 벤치에 검정 반지갑이 놓여 있었어요. 안에 든 건 확인하지 않았고, 학생회관 분실물 보관함에 맡겨 두었습니다. 지갑 특징 말씀해 주시면 확인해 드릴게요.", None, "미래혁신관", "2층 자판기 옆 벤치", "active", None),
    ("kim_sw", "lost", "에어팟 프로 한쪽(왼쪽) 분실", "전자기기", "글로벌경상관 3층 복도", 1, "3교시 끝나고 보니 왼쪽만 없어졌어요. 케이스는 있고 이어폰 한 짝만 잃어버렸습니다. 혹시 주우신 분 연락 부탁드려요.", "airpods-case.jpg", "글로벌경상관", "3층 복도", "active", None),
    ("lee_campus", "found", "베이지색 갤럭시 버즈 케이스 습득", "전자기기", "중앙도서관 4층 열람실", 2, "4층 열람실 창가 자리 콘센트 옆에 있었어요. 케이스 뚜껑에 작은 스티커가 붙어 있습니다. 도서관 데스크에 맡겼습니다.", "galaxy-buds.jpg", "중앙도서관", "4층 열람실 창가", "active", None),
    ("choi_yun", "lost", "회색 후드집업 분실", "의류", "체육관 2층 관람석", 2, "농구 동아리 끝나고 관람석에 벗어 둔 회색 후드집업을 두고 왔어요. 왼쪽 소매에 작은 로고 자수가 있습니다.", None, "체육관", "2층 관람석", "active", None),
    ("shin_helper", "found", "학생증 습득 (22학번 데이터과학부)", "카드/신분증", "학생회관 1층 편의점 앞", 3, "편의점 앞 바닥에서 주웠습니다. 개인정보라 사진은 올리지 않아요. 학생회관 1층 안내데스크에 맡겼으니 학번 확인 후 찾아가세요.", None, "학생회관", "1층 편의점 앞", "resolved", "jung_h"),
    ("jung_h", "lost", "연두색 스탠리 텀블러 분실", "기타", "미래혁신관 401호", 3, "수업 끝나고 책상 옆에 두고 나왔어요. 연두색에 손잡이 있는 텀블러이고 뚜껑에 캐릭터 스티커가 있어요.", "tumbler.jpg", "미래혁신관", "401호 강의실", "active", None),
    ("inchang_helper", "found", "장우산(네이비) 습득", "기타", "본관 1층 로비 우산꽂이", 4, "비 온 날 이후로 계속 꽂혀 있던 네이비색 장우산입니다. 손잡이가 나무 재질이에요. 본관 안내실에 맡겼습니다.", "umbrella.jpg", "본관", "1층 로비 우산꽂이", "active", None),
    ("kim_sw", "found", "검정 필통(펜 여러 자루) 습득", "문구류", "공학관 305호", 5, "강의실 맨 뒷자리 책상 서랍에 있었어요. 검정 천 필통이고 안에 샤프·형광펜 등이 들어 있습니다. 다음 수업 때 강의실 교탁에 둘게요.", None, "공학관", "305호 뒷자리", "active", None),
    ("lee_campus", "lost", "파란색 캠퍼스 백팩 분실", "가방/지갑", "아마랜스홀 로비", 6, "공연 보고 나오면서 로비 소파에 두고 왔어요. 파란색 백팩에 노트북과 전공책이 들어 있습니다. 꼭 연락 부탁드립니다.", None, "아마랜스홀", "1층 로비 소파", "active", None),
    ("park_2023", "found", "아이폰 투명 케이스(스티커 있음) 습득", "전자기기", "생활관 식당 앞", 7, "식당 앞 벤치에서 아이폰용 투명 케이스만 주웠어요. 뒷면에 스티커가 여러 장 붙어 있습니다. 생활관 사감실에 맡겼습니다.", None, "생활관", "식당 앞 벤치", "active", None),
    ("choi_yun", "found", "흰색 에어팟 케이스 습득", "전자기기", "중앙도서관 1층 로비", 9, "로비 소파 틈에서 발견했어요. 흰색 에어팟 케이스이고 이어폰이 들어 있습니다. 도서관 데스크에 맡겼습니다.", "airpods-case.jpg", "중앙도서관", "1층 로비 소파", "resolved", "kim_sw"),
    ("jung_h", "lost", "검정 카드지갑(교통카드 포함) 분실", "카드/신분증", "학생회관 2층 식당", 10, "점심 먹고 트레이 반납하면서 떨어뜨린 것 같아요. 검정 카드지갑에 교통카드와 체크카드가 있었습니다.", None, "학생회관", "2층 식당", "active", None),
    ("shin_helper", "found", "배드민턴 라켓(요넥스) 습득", "스포츠용품", "체육관 입구 신발장", 12, "신발장 위에 라켓 한 자루가 일주일째 그대로예요. 체육관 관리실에 맡겼습니다.", None, "체육관", "입구 신발장", "active", None),
    ("inchang_helper", "found", "파란색 나이키 후드티 습득", "의류", "글로벌경상관 로비", 14, "로비 의자에 걸려 있던 파란색 후드티입니다. 사이즈 L이고 깨끗한 상태예요. 경상관 1층 행정실에 맡겼습니다.", "blue-hoodie.jpg", "글로벌경상관", "1층 로비 의자", "active", None),
]
CHATS = [  # (게시물 제목, 문의자, [(보낸이, 내용, 분 전)])
    ("검정 가죽 반지갑 습득", "jung_h", [("jung_h", "안녕하세요, 혹시 지갑 안에 학생증 있었나요? 어제 미래혁신관에서 잃어버렸어요.", 50), ("park_2023", "네 있었어요! 학생회관 보관함에 맡겼으니 안내데스크에서 학번 확인하고 찾아가시면 돼요.", 42), ("jung_h", "감사합니다 지금 바로 가볼게요!", 40)]),
    ("베이지색 갤럭시 버즈 케이스 습득", "choi_yun", [("choi_yun", "스티커가 어떤 모양인지 여쭤봐도 될까요? 제 거 같아서요.", 300), ("lee_campus", "노란 별 모양 작은 스티커예요. 맞으시면 도서관 데스크에 맡겨 두었어요.", 280)]),
]
REVIEWS = [  # (게시물 제목, from, to, good, bad, comment)
    ("학생증 습득 (22학번 데이터과학부)", "jung_h", "shin_helper", ["답장이 빨라요", "위치를 정확히 알려줬어요"], [], "덕분에 바로 찾았어요. 감사합니다!"),
    ("흰색 에어팟 케이스 습득", "kim_sw", "choi_yun", ["물건을 깨끗하게 보관해줬어요", "친절하고 매너가 좋아요"], [], "도서관 데스크에 잘 맡겨 주셔서 금방 찾았습니다."),
]


def upload(author_id, fname):
    """images/ 의 사진을 작성자 폴더로 Storage 에 올리고 공개 주소를 돌려준다 (_check_img 규칙: 작성자 폴더여야 함)."""
    obj = f"{author_id}/seed-{int(time.time())}-{random.randint(1000, 9999)}.jpg"
    st, r = api("POST", f"/storage/v1/object/post-images/{obj}", (IMG / fname).read_bytes(), prefer=None, raw=True, ctype="image/jpeg")
    if st not in (200, 201): sys.exit(f"사진 업로드 실패 {fname}: {st} {r}")
    return f"{URL}/storage/v1/object/public/post-images/{obj}", obj


def main():
    log = {"posts": [], "objects": [], "rooms": [], "reviews": []}
    titles = {}
    for (who, typ, title, cat, loc, days, desc, img, bld, detail, status, helper) in POSTS:
        img_url = None
        if img:
            img_url, obj = upload(A[who], img); log["objects"].append(obj)
        row = {"author_id": A[who], "type": typ, "title": title, "category": cat, "location": loc,
               "date": (date.today() - timedelta(days=days)).isoformat(), "description": desc, "status": status,
               "resolved_with": A[helper] if helper else None, "views": random.randint(6, 90), "img": img_url,
               "coords": co(bld, detail) if (typ == "found" or random.random() < 0.5) else None,
               "created_at": ago(days, random.randint(9, 20))}
        st, r = api("POST", "/rest/v1/posts", row)
        if st != 201: sys.exit(f"게시물 실패 {title}: {st} {r}")
        pid = r[0]["id"]; titles[title] = pid; log["posts"].append(pid)
        likers = random.sample([n for n in A if n != who], random.randint(0, 3))
        for n in likers:
            api("POST", "/rest/v1/post_likes", {"post_id": pid, "user_id": A[n]}, prefer="return=minimal")
        print("게시물", pid, title, "| 사진" if img_url else "", "| 좋아요", len(likers))
    for title, guest, msgs in CHATS:
        pid = titles[title]; owner = next(p[0] for p in POSTS if p[2] == title)
        st, r = api("POST", "/rest/v1/chat_rooms", {"post_id": pid, "owner_id": A[owner], "guest_id": A[guest]})
        if st != 201: print("채팅방 실패", st, r); continue
        rid = r[0]["id"]; log["rooms"].append(rid)
        for sender, body, mins in msgs:
            api("POST", "/rest/v1/chat_messages", {"room_id": rid, "sender_id": A[sender], "body": body,
                                                   "created_at": (datetime.now(timezone.utc) - timedelta(minutes=mins)).isoformat()}, prefer="return=minimal")
        print("채팅방", rid, title, len(msgs), "개 메시지")
    for title, f, t, good, bad, c in REVIEWS:
        st, r = api("POST", "/rest/v1/reviews", {"post_id": titles[title], "from_id": A[f], "to_id": A[t], "good_tags": good, "bad_tags": bad, "comment": c, "returned": True})
        if st == 201: log["reviews"].append(r[0]["id"]); print("매너 평가", r[0]["id"], title)
        else: print("매너 평가 실패", st, r)
    LOG.parent.mkdir(exist_ok=True); LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1))
    print("완료 — 기록:", LOG)


def undo():
    if not LOG.exists(): sys.exit("기록 파일이 없어요")
    log = json.loads(LOG.read_text())
    for rid in log["reviews"]: api("DELETE", f"/rest/v1/reviews?id=eq.{rid}", prefer="return=minimal")
    for rid in log["rooms"]: api("DELETE", f"/rest/v1/chat_rooms?id=eq.{rid}", prefer="return=minimal")
    for pid in log["posts"]: api("DELETE", f"/rest/v1/posts?id=eq.{pid}", prefer="return=minimal")
    for obj in log["objects"]: api("DELETE", f"/storage/v1/object/post-images/{obj}", prefer=None)
    LOG.unlink(); print("되돌림: 게시물", len(log["posts"]), "채팅방", len(log["rooms"]), "평가", len(log["reviews"]), "사진", len(log["objects"]))


if __name__ == "__main__":
    undo() if "--undo" in sys.argv else main()
