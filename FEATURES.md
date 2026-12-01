# 기능 상세 및 코드 설명

## 목차

1. [전체 구조](#1-전체-구조)
2. [화면 구성](#2-화면-구성)
3. [데이터 모델](#3-데이터-모델)
4. [인증 시스템](#4-인증-시스템)
5. [대학 선택](#5-대학-선택)
6. [게시물 피드 & 필터](#6-게시물-피드--필터)
7. [게시물 등록 / 수정 / 삭제](#7-게시물-등록--수정--삭제)
8. [지도 기능](#8-지도-기능)
9. [좋아요 & 조회수](#9-좋아요--조회수)
10. [1:1 채팅](#10-11-채팅)
11. [유저 프로필](#11-유저-프로필)
12. [상태 변경](#12-상태-변경)
13. [매너온도](#13-매너온도)

---

## 1. 전체 구조

```
server.py          FastAPI 서버: index.html · 사진 분석(CLIP) · backend 라우터
backend.py         DB API: 회원가입(학교 이메일 인증) · 게시판 · 1:1 채팅 · 매너 평가 · 사진 저장
samples.json       샘플 게시물·리뷰·자동 답장 (서버가 처음 한 번 DB에 넣음, 데모 모드도 사용)
data/              SQLite DB(findapp.db)와 올린 사진(uploads/) — 깃에 올리지 않음
supabase/          Supabase 로 운영할 때: schema.sql(테이블·보안 규칙·함수) · seed.sql(샘플)
index.html
├── <head>
│   └── Leaflet CSS/JS (지도)
├── <body>  — 모든 화면을 하나의 HTML에 포함
│   ├── #auth-scr       로그인 / 회원가입
│   ├── #univ-scr       대학 선택
│   ├── #app            메인 피드
│   ├── #reg-ov         게시물 등록/수정 모달
│   ├── #det-ov         게시물 상세 모달
│   ├── #chat-scr       채팅방
│   ├── #chatlist-scr   채팅 목록
│   ├── #profile-scr    유저 프로필
│   ├── #menu-ov        사이드 메뉴
│   └── #spick-ov       상태 변경 바텀시트
└── <script>  — 모든 로직 (약 900줄)
```

**설계**: 화면은 빌드 도구 없이 `index.html` 하나에 있고, 데이터는 같은 서버(`server.py` + `backend.py`)의
`api/…` 주소로 주고받습니다. 앱 안에서는 모든 서버 호출이 `API` 객체 하나를 거칩니다
(`serverApi` = 우리 서버, `makeSupabaseApi()` = Supabase, `makeDemoApi()` = 데모 모드용 메모리 버전 — 응답 모양은 모두 같음).
`index.html` 의 `SUPABASE_URL`·`SUPABASE_ANON` 을 넣으면 Supabase, 비워 두면 우리 서버를 씁니다.
Supabase 버전은 테이블을 직접 읽고 쓰지 않고 `supabase/schema.sql` 의 함수(rpc)만 부르며, 같은 규칙을 DB 함수가 지킵니다.

---

## 2. 화면 구성

화면은 `z-index` 스택으로 관리되며, `display:none` / `display:flex` 또는 `.on` 클래스 토글로 전환합니다.

| 화면 | z-index | 전환 방식 |
|---|---|---|
| `#auth-scr` (인증) | 10002 | `style.display` |
| `#univ-scr` (대학 선택) | 10001 | `style.display` |
| `#menu-ov` (사이드 메뉴) | 4000 | `.on` 클래스 |
| `#rev-ov` (매너 평가) | 3100 | `.on` 클래스 |
| `#spick-ov` (상태 픽커) | 3000 | `.on` 클래스 |
| `#helper-ov` (해결 도우미 선택) | 3000 | `.on` 클래스 |
| `#profile-scr` (프로필) | 2500 | `.on` 클래스 |
| `#chat-scr` (채팅방) | 2000 | `.on` 클래스 |
| `#det-ov` (상세) | 1600 | `.on` 클래스 |
| `#chatlist-scr` (채팅 목록) | 1500 | `.on` 클래스 |
| `#app` (메인 피드) | — | `style.display` |

**FAB(플로팅 버튼)** 은 모달이 열릴 때 `display:none`으로 숨기고, 닫힐 때 복원합니다.
단, 채팅·프로필 등 복수의 화면이 중첩될 수 있으므로 `closeXxx()` 함수마다 다른 화면이 열려있는지 체크 후 복원합니다.

```javascript
function closeDet(){
  document.getElementById('det-ov').classList.remove('on');
  var profOpen = document.getElementById('profile-scr').classList.contains('on');
  if (!profOpen) document.querySelector('.fab-wrap').style.display = '';
}
```

---

## 3. 데이터 모델

SQLite (`data/findapp.db`). 테이블 정의는 `backend.py` 의 `SCHEMA`.
누가 무엇을 바꿀 수 있는지는 서버가 로그인 토큰으로 확인합니다 (앱이 보낸 닉네임을 믿지 않음).

| 테이블 | 내용 | 규칙 |
|---|---|---|
| `users` | 학번(로그인 아이디) · 학교 이메일 · 닉네임 · 비밀번호 해시(scrypt) | 학번·이메일·닉네임은 각각 하나뿐. 샘플 글쓴이는 `is_sample=1` (로그인 불가) |
| `pending_signups` | 인증 코드를 기다리는 가입 신청 (코드는 해시로 저장) | 10분 유효, 5번 틀리면 다시 받기, 재전송은 60초에 한 번 |
| `sessions` | 로그인 토큰(해시) | 30일 유효, 로그아웃하면 삭제 |
| `posts` | 게시물 (`author_id`, `resolved_with` 는 사용자 id) | 수정·삭제·상태 변경은 글쓴이만 |
| `post_likes` | (게시물, 사용자) 좋아요 | 한 사람당 한 번 |
| `post_views` | (게시물, 사용자) 조회 기록 | 조회수는 한 사람당 한 번만 오름 |
| `chat_rooms` | 게시물 · 글쓴이 · 문의한 사람 · 각자 마지막으로 읽은 메시지 · 나가기 여부 | (게시물, 문의한 사람)마다 방 하나 |
| `chat_messages` | 방 · 보낸 사람 · 내용 · 시각 | 그 방의 두 사람만 읽고 씀 |
| `reviews` | 매너 평가 (보낸·받은 사람 id, 항목, 후기, `returned`) | 해결된 거래의 두 사람만, 서로 한 번씩 |

앱이 받는 게시물 모양은 예전과 같습니다: `author`, `resolved_with` 는 닉네임, `likes` 는 닉네임 배열.

### 전역 상태 객체 `ST`

```javascript
var ST = {
  posts: [],      // 서버에서 받은 게시물
  me: '',         // 로그인한 유저 닉네임
  rooms: {},      // 열어 본 채팅방 { id, post_id, other, msgs: [...], after }
  roomList: [],   // 내 채팅방 목록 (채팅 목록 · 안 읽은 수 배지)
  reviews: [],    // 매너 평가
  // 필터·화면 상태: tab, sf, cf, q, regType, photoUrl, editId, mapCoords ...
};
```

### localStorage 사용처

| 키 | 내용 |
|---|---|
| `findapp_token` | 로그인 토큰 (매 요청에 `Authorization: Bearer …` 로 보냄) |
| `cjd2_lastUniv` | 마지막 선택 대학 |

쿠키 대신 토큰을 쓰는 이유: 공개 주소(`ahnbi4.suwon.ac.kr:5400`)를 다른 학생 앱들과 같이 쓰므로 쿠키가 섞일 수 있습니다.

---

## 4. 인증 시스템

학번 로그인 + 학교 이메일(@suwon.ac.kr) 인증 코드. 메일 서버 설정은 `SETUP.md` 참고.

| 단계 | 화면 | API |
|---|---|---|
| 회원가입 신청 | `#auth-signup` 학번·학교 이메일·닉네임·비밀번호 | `POST api/auth/signup` → 6자리 코드를 메일로 보냄 |
| 이메일 인증 | `#auth-verify` 코드 입력 | `POST api/auth/verify` → 계정 생성 + 토큰 |
| 코드 다시 받기 | `#auth-verify` | `POST api/auth/resend` (60초에 한 번) |
| 로그인 | `#auth-login` 학번 + 비밀번호 | `POST api/auth/login` → 토큰 |
| 자동 로그인 | 시작할 때 | 저장된 토큰으로 `GET api/auth/me` |
| 로그아웃 | 메뉴 | `POST api/auth/logout` |

- 인증을 마치기 전에는 계정이 없어서 학번·닉네임을 차지하지 않습니다.
- 학교 이메일이 아니면 서버가 거절해서 메일도 나가지 않습니다.
- 토큰이 만료·무효가 되면(서버가 401) 자동으로 로그인 화면으로 돌아갑니다.
- 데모 모드(`?demo=1`)는 로그인 없이 `데모사용자`로 바로 입장합니다.

---

## 5. 대학 선택

60개 대학을 `UNIVS` 객체에 하드코딩하여 서울권/경기인천권으로 분류합니다.

```javascript
var UNIVS = {
  seoul: [
    { name: '서울대학교', loc: '서울 관악구' },
    // ... 30개
  ],
  gyeonggi: [
    { name: '아주대학교', loc: '경기 수원시' },
    // ... 30개
  ]
};
```

검색 시 두 지역을 합쳐 필터링합니다:

```javascript
function renderUnivList() {
  var list;
  if (univQ.trim()) {
    var q = univQ.toLowerCase();
    list = UNIVS.seoul.concat(UNIVS.gyeonggi).filter(function(u) {
      return u.name.toLowerCase().indexOf(q) >= 0
          || u.loc.toLowerCase().indexOf(q) >= 0;
    });
  } else {
    list = UNIVS[curRegion];
  }
  // ...
}
```

대학 선택 시 `selectUniv(name)` → `initData()` → 서버(`GET api/posts`)에서 게시물 · 평가 · 내 채팅방 목록을 불러옵니다.
대학별로 게시물이 완전히 분리됩니다 (`posts.univ = '서울대학교'` 식으로 필터).

---

## 6. 게시물 피드 & 필터

### 필터 파이프라인 `getFeed()`

```javascript
function getFeed() {
  var ps = ST.posts.slice().sort(function(a, b) { return b.id - a.id; });
  // 1) 탭 필터
  if (ST.tab === 'lost')    ps = ps.filter(p => p.type === 'lost');
  if (ST.tab === 'found')   ps = ps.filter(p => p.type === 'found');
  // 2) 상태 필터
  if (ST.sf === 'active')   ps = ps.filter(p => p.status === 'active');
  if (ST.sf === 'resolved') ps = ps.filter(p => p.status === 'resolved');
  // 3) 카테고리 필터
  if (ST.cf) ps = ps.filter(p => p.category === ST.cf);
  // 4) 텍스트 검색 (제목 + 위치 + 설명)
  if (ST.q) {
    var q = ST.q.toLowerCase();
    ps = ps.filter(p =>
      (p.title + p.location + (p.desc || '')).toLowerCase().indexOf(q) >= 0
    );
  }
  return ps;
}
```

서버에서 가져온 데이터를 클라이언트에서 필터링합니다.
데이터가 이미 `ST.posts`에 메모리 캐싱되어 있어 매번 DB 요청을 하지 않습니다.

### 상단 통계 칩 (`setStat`)

전체 / 찾는 중 / 보관 중 / 해결됨 칩을 클릭하면 탭·상태 필터를 한 번에 설정합니다:

```javascript
function setStat(k) {
  var tabMap = { all:'all', lost:'lost', found:'found', done:'all' };
  var sfMap  = { all:'all', lost:'active', found:'active', done:'resolved' };
  ST.tab = tabMap[k];
  ST.sf  = sfMap[k];
  render();
}
```

---

## 7. 게시물 등록 / 수정 / 삭제

### 등록 · 수정 · 삭제

```javascript
var body = { type, title, category, location, date, desc, coords, img: ST.photoUrl || null };
replacePost(await API.updatePost(ST.editId, body));   // 수정
ST.posts.unshift(await API.createPost(body));          // 등록
await API.deletePost(id);                              // 삭제
```

서버가 저장한 게시물을 그대로 돌려주므로 `ST.posts` 를 그 값으로 바꿉니다 (`replacePost`).
수정·삭제는 글쓴이만 가능합니다 (서버가 403).
게시물을 지우면 그 글의 채팅방과 올린 사진 파일도 함께 지워집니다.

### 사진 업로드

앱은 사진을 줄여(`shrinkPhoto`, 긴 변 1280) `data:image/jpeg;base64,…` 로 보냅니다.
서버는 이를 JPEG 파일로 다시 저장해(긴 변 최대 1600, 위치 정보 등 EXIF 제거) `data/uploads/` 에 두고,
게시물에는 `uploads/<파일명>.jpg` 경로만 저장합니다. 사진은 `GET uploads/<파일명>` 으로 받습니다.
외부 주소의 사진은 받지 않습니다.

---

## 8. 지도 기능

Leaflet.js와 OpenStreetMap을 사용합니다. 주소 검색은 Nominatim API를 호출합니다.

### 주소 → 좌표 변환

```javascript
function searchMapAddr() {
  var url = 'https://nominatim.openstreetmap.org/search'
    + '?q=' + encodeURIComponent(q)
    + '&format=json&limit=1&accept-language=ko';
  fetch(url).then(r => r.json()).then(function(data) {
    var lat = parseFloat(data[0].lat);
    var lng = parseFloat(data[0].lon);
    var addr = data[0].display_name.split(',').slice(0, 3).join(', ');
    placeRegMarker(lat, lng, addr);
  });
}
```

선택한 좌표는 `ST.mapCoords = { lat, lng, addr }`에 저장되고, 게시물 등록 시 `coords` 컬럼(jsonb)에 함께 저장됩니다.

상세 보기에서 `coords`가 있으면 지도를 렌더링합니다:

```javascript
if (p.coords) {
  setTimeout(function() { initDetMap(p.coords.lat, p.coords.lng); }, 80);
}
```

`setTimeout(80ms)` 딜레이는 DOM에 지도 컨테이너가 삽입된 후 Leaflet이 초기화되도록 보장하기 위함입니다.

### 핀 규칙 (수원대 고정)

- 학교는 `수원대학교`로 고정되며 학교 선택/변경 화면은 사용하지 않습니다 (`SCHOOL`).
- **습득물은 지도 핀이 필수**, 분실물은 선택입니다 (`syncMapReq()`, 등록 시 `ST.mapCoords` 검사).
- 핀은 지도 클릭, 주소 검색, `📡 내 위치`(GPS)로 찍고, 드래그로 옮길 수 있습니다. 클릭·드래그한 좌표는 Nominatim reverse로 주소를 채웁니다.
- 모든 지도는 수원대 중심 반경 약 5km(`NEAR_BOUNDS`)로 제한되며, 범위 밖에는 핀을 찍을 수 없습니다.
- 핀을 찍으면 지도 아래 `상세 위치` 칸(예: 공학관 3층 302호 앞)에 적을 수 있고 `coords.detail`에 저장됩니다.
- 피드의 `🗺️ 지도` 탭에서 진행 중이고 핀이 있는 **습득물만** 한 지도에서 볼 수 있고, 핀을 누르면 상세로 이동합니다 (`openAllMap()`).

---

## 9. 좋아요 & 조회수

- 좋아요: `API.like(id)` → 서버가 (게시물, 나)를 넣거나 빼고 좋아요 누른 닉네임 목록을 돌려줍니다. 동시에 눌러도 서로 덮어쓰지 않습니다.
- 조회수: 상세를 처음 열 때 `API.view(id)` → 서버가 한 사람당 한 번만 올립니다.

---

## 10. 1:1 채팅

게시물마다 **글쓴이 ↔ 문의한 사람** 방이 하나씩 생깁니다. 한 게시물에 여러 사람이 문의하면 방도 여러 개입니다.

| 동작 | 함수 | API |
|---|---|---|
| 게시물에서 "채팅하기" | `doChat(postId)` | `POST api/chat/rooms` — 방을 열거나 만듦 (내 글에는 불가) |
| 채팅 목록 | `openChatList()` · `refreshRooms()` | `GET api/chat/rooms` — 내가 글쓴이거나 문의한 사람인 방 (메시지 있는 방만) |
| 메시지 받기 | `pollChat()` | `GET api/chat/rooms/{id}/messages?after=마지막id` |
| 메시지 보내기 | `sendMsg()` | `POST api/chat/rooms/{id}/messages` |
| 읽음 처리 | `pollChat()` | `POST api/chat/rooms/{id}/read` |
| 나가기 | `leaveChat()` | `POST api/chat/rooms/{id}/leave` — 상대가 새 메시지를 보내면 다시 보임 |

- **새 메시지 확인**: 우리 서버는 채팅 화면이 열려 있으면 2.5초마다(`CHAT_POLL_MS`), 그 밖에는 15초마다 채팅 목록을 다시 받아 헤더 배지(안 읽은 메시지 수)를 갱신합니다. 탭이 안 보일 때는 쉽니다.
- Supabase 는 Realtime(`API.watch`)으로 내 방의 새 메시지를 바로 받고, 주기 확인은 놓친 메시지용으로만 합니다 (채팅 화면 10초).
- 글쓴이 쪽 목록에는 "내 글 문의" 표시가 붙습니다.
- 다른 사람의 방은 읽을 수도 쓸 수도 없습니다 (서버가 404).

### 샘플 글쓴이 자동 응답

샘플 글쓴이(`samples.json` 의 `authors`)에게 메시지를 보내면 시연용 답이 옵니다.
`scripted_replies` 에 게시물 제목이 있으면 그 답을 순서대로(다 쓰면 멈춤), 없으면 `random_replies` 중 하나.
서버는 `backend.py` 의 `sample_reply()`, 데모 모드는 `makeDemoApi()` 의 `send` 가 같은 규칙으로 처리합니다.

---

## 11. 유저 프로필

`openProfile(author)` — 특정 닉네임을 가진 유저의 게시물을 `ST.posts`에서 필터링하여 표시합니다. 서버에 다시 묻지 않고 이미 불러온 데이터를 사용합니다.

```javascript
function openProfile(author) {
  var posts = ST.posts
    .filter(p => p.author === author)
    .sort((a, b) => b.id - a.id);
  // 통계 및 게시물 목록 렌더링
}
```

통계 카드:
- **전체 게시물**: `posts.length`
- **분실물**: `type === 'lost' && status !== 'resolved'`
- **습득물**: `type === 'found' && status !== 'resolved'`
- **해결됨**: `status === 'resolved'`

---

## 12. 상태 변경

게시물 작성자만 상태를 변경할 수 있습니다. 상세 보기에서 `isMine` 조건으로 버튼을 제어합니다:

```javascript
var isMine = p.author === ST.me;
var actBtns = isMine
  ? likeBtn + editBtn + statusBtn + deleteBtn
  : likeBtn + chatBtn;
```

바텀시트 픽커에서 선택 시:

```javascript
async function pickStatus(status) {
  if (status === 'resolved') { openHelperPicker(id); return; }  // 13장 매너온도 흐름
  replacePost(await API.setStatus(id, status));   // 서버가 글쓴이인지 확인
  openDet(id);  // 상세 보기 새로고침 (views 중복 카운트 방지됨)
}
```

---

## 13. 매너온도

당근마켓 매너온도처럼, 물건을 주고받은 두 사람이 서로 남긴 평가로 온도가 오르내립니다.

### 흐름

1. 작성자가 상태를 **해결됨**으로 바꾸면 `#helper-ov`가 열립니다. "누구 덕분에 해결됐나요?"
   - 그 글에서 채팅한 사람 목록 (`chat_messages.from_user`, 작성자 제외)
   - 닉네임 직접 입력 (가입한 닉네임만, 본인 불가)
   - "상대 없이 해결됨으로 바꾸기" (평가 안 함)
2. 고르면 `posts.resolved_with`에 저장하고, 바로 상대 평가 창(`#rev-ov`)을 띄웁니다.
3. 상대방은 그 글 상세 화면에서 **⭐ 매너 평가 남기기** 버튼으로 평가합니다 (`pendingReviewTarget()`).
4. 같은 글에서 같은 상대에게는 한 번만 평가할 수 있습니다 (`reviews` 의 unique 제약 + `hasReviewed()`).
5. 다시 **진행 중**으로 바꾸면 `resolved_with`는 비워지고, 이미 남긴 평가는 그대로 남습니다.

### 평가 항목 (`GOOD_TAGS` / `BAD_TAGS`)

| 😊 좋았어요 | 😞 아쉬웠어요 |
|---|---|
| 답장이 빨라요 | 연락이 끊겼어요 |
| 약속 시간을 잘 지켜요 | 약속을 지키지 않았어요 |
| 물건을 깨끗하게 보관해줬어요 | 불친절했어요 |
| 위치를 정확히 알려줬어요 | 물건 상태가 설명과 달랐어요 |
| 친절하고 매너가 좋아요 | |

한 줄 후기(100자)는 선택입니다.

### 온도 계산 `mannerOf(nick)`

온도는 따로 저장하지 않고 `reviews` 표에서 매번 계산합니다. 계산식을 바꿔도 데이터가 꼬이지 않습니다.

| 항목 | 값 (`MANNER`) |
|---|---|
| 시작 온도 | 36.5°C |
| 좋은 항목 1개 | +0.1° |
| 아쉬운 항목 1개 | −0.3° |
| 물건을 찾아준 사람이 받은 평가에 아쉬운 항목이 없을 때 | +0.5° (찾아준 물건 수 +1) |
| 범위 | 0 ~ 99°C |

"찾아준 사람"은 분실물 글이면 `resolved_with`, 습득물 글이면 작성자입니다. 평가를 저장할 때 `reviews.returned`에 기록합니다.

### 온도 칭호 (`TIERS`)

| 온도 | 칭호 |
|---|---|
| 36.5° ~ | 🌱 갓 입학한 새내기 |
| 38° ~ | ☕ 따뜻한 선배 |
| 42° ~ | 🧤 손난로 같은 사람 |
| 48° ~ | 🔥 캠퍼스 난로 |
| 55° ~ | 🌡️ 인간 온풍기 |
| 65° ~ | ☀️ 걸어다니는 햇살 |
| 80° ~ | 🌋 찾았대 용광로 |

36.5°C 아래는 칭호를 보여주지 않습니다.

### 화면에 보이는 곳

- **프로필**: 온도, 막대, 표정, 칭호, 찾아준 물건 수, 받은 칭찬 목록, 최근 후기 3개
  - 👎 항목과 아쉬운 평가의 후기는 **본인 프로필에서만** 보입니다.
- **게시물 상세**: 작성자 옆 온도 칩, 해결된 글은 "🤝 @상대 님과 해결됐어요"
- **채팅 헤더**: 상대 닉네임 옆 온도 칩
- **메뉴**: 내 매너온도

### 저장 규칙 (`POST api/reviews`)

- 해결된 게시물에서 **글쓴이 ↔ 도와준 사람(`resolved_with`)** 끼리만, 서로 한 번씩 남길 수 있습니다.
- `returned`(받은 사람이 물건을 찾아준 사람인지)는 서버가 정합니다: 분실물이면 도와준 사람, 습득물이면 글쓴이.
- 도와준 사람 후보는 그 글에 채팅한 사람들입니다 (`GET api/posts/{id}/partners`).

### 데모 모드

샘플 평가 10개(`samples.json` 의 `reviews`)가 함께 채워집니다. 해결된 샘플 글 "파란색 나이키 후드 분실"은 데모사용자가 찾아준 것으로 되어 있어서, 그 글 상세에서 바로 평가 흐름을 볼 수 있습니다.
