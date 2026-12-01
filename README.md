# 찾았대 🔍

> 대학교 분실물 통합 플랫폼 — HTML 한 파일 + FastAPI 서버(SQLite) 또는 Supabase

분실물/습득물 게시글을 올리고, 글쓴이와 1:1 채팅으로 연락할 수 있는 모바일 웹 앱입니다.

---

## 주요 기능

| 기능 | 설명 |
|---|---|
| 회원가입 / 로그인 | 학번 로그인, 학교 이메일(@suwon.ac.kr) 인증 코드로 본인 확인 |
| 대학 선택 | 서울권·경기/인천권 60개 대학 검색·선택 |
| 게시물 피드 | 분실물·습득물 카드 목록, 카테고리·상태·텍스트 필터 |
| 게시물 등록/수정/삭제 | 사진 업로드(서버에 파일로 저장), 지도 핀 (Leaflet + Nominatim), 글쓴이만 수정·삭제 |
| 좋아요 / 조회수 | 한 사람당 좋아요 1번, 조회수 1번 |
| 1:1 채팅 | 게시물마다 글쓴이 ↔ 문의한 사람 방, 안 읽은 메시지 배지 |
| 매너온도 | 해결된 거래의 상대에게 평가, 온도·칭호로 표시 |
| 상태 변경 | 게시물 상태를 '진행 중' ↔ '해결됨'으로 전환 |
| 유저 프로필 | 작성자 클릭 시 해당 유저의 게시물 통계·목록 조회 |

---

## 문서

| 파일 | 내용 |
|---|---|
| [FEATURES.md](./FEATURES.md) | 기능 상세 설명 및 코드 구조 |
| [SETUP.md](./SETUP.md) | 서버 실행 · 인증 메일(SMTP) · Supabase 로 운영하기 |

---

## 기술 스택

- **프론트엔드**: Vanilla HTML / CSS / JavaScript (단일 파일)
- **백엔드**: FastAPI (`server.py`, `backend.py`) + SQLite, 또는 Supabase (`supabase/schema.sql`) — `index.html` 의 `SUPABASE_URL` 로 선택
- **사진 분류**: CLIP (`server.py`)
- **지도**: [Leaflet.js](https://leafletjs.com) + [OpenStreetMap](https://www.openstreetmap.org) + [Nominatim](https://nominatim.org) 주소 검색

## 빠른 시작

```bash
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 6000
```

- 로그인 없이 둘러보기: 주소 끝에 `?demo=1`
- 학교 이메일 인증 메일을 실제로 보내려면 [SETUP.md](./SETUP.md)의 SMTP 설정이 필요합니다.
- Supabase 로 운영하려면 [SETUP.md 6장](./SETUP.md#6-supabase-로-운영하기)을 따르세요.
