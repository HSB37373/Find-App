# 서버 실행 · 설정 가이드

찾았대는 데이터를 두 가지 방식 중 하나로 저장할 수 있습니다. 앱 기능과 규칙은 같습니다.

| 방식 | 데이터 | 고르는 법 |
|---|---|---|
| **우리 서버** (기본) | `server.py` + SQLite 파일 (`data/`) | `index.html` 의 `SUPABASE_URL` 을 비워 둠 |
| **Supabase** | Supabase 클라우드 (PostgreSQL · Auth · Realtime · Storage) | `SUPABASE_URL`·`SUPABASE_ANON` 을 넣음 → [6장](#6-supabase-로-운영하기) |

어느 방식이든 사진 AI 자동완성(`api/analyze`)은 `server.py` 가 떠 있어야 동작합니다 (없으면 자동완성만 건너뜀).
비슷한 글 찾기(유사도 매칭)의 사진 비교(`api/match/images`)도 같습니다. 이 기능은 Workers AI 멀티모달 임베딩(`@cf/google/embeddinggemma-2`, 환경변수 `CF_EMBED_MODEL`)을 쓰며 `CF_ACCOUNT_ID`·`CF_API_TOKEN` 이 없으면 사진 비교만 건너뛰고 글 내용으로만 비교합니다. 사진 벡터는 `data/imgvec.db` 에 캐시되고 하루 호출 상한은 `EMB_DAILY_CAP`(기본 3000)입니다.

### 푸시 알림 (앱을 꺼도 휴대폰·컴퓨터로)
- 사용자는 설정 › 알림 설정에서 '이 기기에서 푸시 알림 받기'를 누르고, 1:1 채팅·유사도 매칭·관심 등록·매너 평가를 종류별로 켜고 끈다.
- 서버(`push.py`)는 20초마다 Supabase 의 새 채팅·좋아요·평가·게시물을 읽어, 켜 둔 사람에게만 웹 푸시를 보낸다. 새 게시물은 앱과 같은 매칭 코드(`push_match.js`, node)로 계산한다.
- 필요한 것: 서버 환경변수 `SUPABASE_URL`·`SUPABASE_SERVICE_KEY`(`~/work/.secrets/supabase_env` 를 실행 전에 source), VAPID 키 `~/work/.secrets/vapid.json`(저장소에 올리지 않음), `pip install pywebpush`. 구독 정보는 `data/push.db`.
- 아이폰은 Safari에서 '홈 화면에 추가' 후 그 아이콘으로 열어야 푸시를 켤 수 있다(iOS 16.4+).

### 지도·거리뷰 키
- 둘 다 브라우저에서 바로 불러오는 공개용 키라 `index.html` 에 있고, 등록한 주소에서만 동작합니다. 다른 주소에서 띄우면 지도·거리뷰만 빠지고 나머지는 동작합니다.
- **카카오 지도** (`KAKAO_KEYS`): developers.kakao.com › 내 애플리케이션 › 플랫폼 › Web 사이트 도메인에 서비스 주소를 등록하고 JavaScript 키를 넣습니다.
- **네이버 거리뷰** (`NAVER_KEYS`): console.ncloud.com › Maps › Application 에서 Dynamic Map 을 고르고, Web 서비스 URL 에 경로까지(`https://ahnbi4.suwon.ac.kr:5400/262ac22016103/`) 등록한 뒤 **Client ID** 를 넣습니다. Client Secret 은 쓰지 않으며 저장소에 넣지 않습니다. 이용량 › 한도 설정에서 '한도 초과 사용 허용 안 함'으로 두면 무료 이용량(대표 계정 월 600만 회) 안에서만 씁니다.
- 네이버 거리뷰가 없거나 인증이 실패하면 카카오 로드뷰로 대신 띄웁니다. 보안 정책(CSP)에 두 지도 주소가 들어 있습니다(`server.py`).

### 비밀번호 찾기
- 로그인 화면 › 비밀번호 찾기 → 학교 이메일 → 인증 코드 → 새 비밀번호. 자체 서버 모드는 `/api/auth/forgot`·`/api/auth/reset`(가입 인증과 같은 메일 발송·한도, 재설정 시 기존 로그인 전부 해제).
- **Supabase 모드**는 `resetPasswordForEmail` 로 'Reset Password' 메일을 보냅니다. 두 방식 중 하나가 되도록 대시보드 설정이 필요합니다.
  1) 코드 방식(권장, 가입 인증과 같은 경험): Authentication › Email Templates › **Reset Password** 본문에 `{{ .Token }}`(6자리 코드)을 넣습니다. 앱은 코드를 `verifyOtp(type: 'recovery')` 로 확인합니다.
  2) 링크 방식: 템플릿의 `{{ .ConfirmationURL }}` 링크를 그대로 두고, Authentication › URL Configuration › Redirect URLs 에 앱 주소(`https://ahnbi4.suwon.ac.kr:5400/262ac22016103/`)를 추가합니다. 링크로 들어오면 앱이 복구 세션을 감지해 새 비밀번호만 받습니다.

### 가입 동의 기록과 신고 처리
- 가입 때 이용약관·개인정보 수집이용·사진/채팅 저장 안내(3개 필수)에 동의해야 인증 코드를 보냅니다. 동의 기록(버전·시각·항목)은
  Supabase 모드에서는 Auth 사용자의 메타데이터(`raw_user_meta_data.consent`), 자체 서버 모드에서는 `users.consent` 에 남습니다.
  약관 전문은 `index.html` 의 `POLICY_DOCS`(시행일 `POLICY_VERSION`)에 있고, 설정 › 이용약관·개인정보 처리방침에서 다시 볼 수 있습니다.
- 사용자 신고(게시물·프로필·채팅 화면의 '신고')는 고객센터 문의로 접수됩니다: Table Editor › `inquiries` 에서 `kind = 'report'` 로 걸러 보세요.
  본문 첫 줄에 `[신고] 대상 @닉네임 · 게시물 #번호 · 채팅방 #번호`, 둘째 줄에 사유가 적혀 있고, 증거 캡처는 `img` 에 있습니다.
  처리 결과는 같은 행의 `reply` 에 적으면 신고자 앱에 답변으로 전달됩니다. 제재(게시물 삭제·계정 제한)는 대시보드에서 직접 합니다.

## 목차

1. [실행](#1-실행)
2. [데이터가 저장되는 곳](#2-데이터가-저장되는-곳)
3. [학교 이메일 인증 메일(SMTP) 설정](#3-학교-이메일-인증-메일smtp-설정)
4. [실습 서버에 띄우기](#4-실습-서버에-띄우기)
5. [문제 해결](#5-문제-해결)
6. [Supabase 로 운영하기](#6-supabase-로-운영하기)

---

## 1. 실행

```bash
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 6000
```

처음 실행하면 `data/findapp.db` 가 만들어지고 샘플 게시물 7개·매너 평가 10개(`samples.json`)가 한 번 들어갑니다.
샘플을 지워도 다시 생기지 않습니다.

- 로그인 없이 둘러보기: 주소 끝에 `?demo=1` (브라우저 메모리에서만 동작, 새로고침하면 초기화)

---

## 2. 데이터가 저장되는 곳

| 경로 | 내용 |
|---|---|
| `data/findapp.db` | 회원, 게시물, 채팅, 매너 평가 (SQLite) |
| `data/uploads/` | 게시물 사진 (JPEG) |

- `data/` 는 깃에 올리지 않습니다 (`.gitignore`). 회원 정보가 들어 있으니 다른 곳에 공유하지 마세요.
- 처음부터 다시 시작하려면 서버를 끄고 `data/` 폴더를 지운 뒤 다시 켭니다.
- 백업은 서버를 끈 상태에서 `data/` 폴더를 통째로 복사하면 됩니다.
- 다른 위치를 쓰려면 환경변수 `FINDAPP_DATA=/경로` 를 주고 실행합니다.

---

## 3. 학교 이메일 인증 메일(SMTP) 설정

회원가입은 학교 이메일(@suwon.ac.kr)로 받은 6자리 코드를 입력해야 끝납니다.
메일을 보내려면 서버를 띄우는 셸에 SMTP 정보를 환경변수로 넣습니다. **비밀번호를 코드나 깃허브에 넣지 마세요.**

### Brevo API 로 보내는 예 (성후가 세팅한 방식, 권장)

SMTP 계정 없이 HTTP API 로 보냅니다. 무료 하루 300통.

1. https://www.brevo.com 가입 → **Senders** 에서 보내는 주소(예: 팀 Gmail)를 추가하고 메일로 온 인증을 완료
   - 내 도메인이 없으므로 실제 발신 주소는 `...@brevosend.com` 으로 바뀌어 나갑니다. 스팸함으로 갈 수 있으니 처음에 꼭 테스트하세요.
2. **SMTP & API › API Keys** 에서 API 키 발급
3. `.env` 에 `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` 입력 후 서버 실행 → `api/health` 의 `"mail": "brevo"` 이면 설정 완료
4. 처음 발송 시 "account not activated" 류 오류가 나면 Brevo 계정 활성화(본인 확인)를 먼저 마쳐야 합니다. 오류 내용은 서버 터미널에 `[auth] Brevo 발송 실패 ...` 로 찍힙니다.

남용 방지(서버가 적용): 같은 주소 재발송 60초 간격·하루 5통, IP당 시간당 10통, 서버 전체 하루 250통(`EMAIL_DAILY_CAP`).

### Gmail 로 보내는 예

1. 발송용 Gmail 계정 → Google 계정 관리 → **보안** → **2단계 인증** 켜기
2. 같은 화면의 **앱 비밀번호**에서 새 앱 비밀번호(16자리)를 만듭니다
3. 서버를 띄우기 전에:

```bash
export SMTP_HOST=smtp.gmail.com
export SMTP_PORT=587
export SMTP_USER=보내는주소@gmail.com
export SMTP_PASS=앱비밀번호16자리
uvicorn server:app --host 0.0.0.0 --port 6000
```

매번 입력하기 번거로우면 `~/work/AI 챌린지/.env.smtp` 같은 파일에 위 `export` 줄을 적어 두고
`source .env.smtp` 후 실행합니다. `.env` 로 시작하는 파일은 `.gitignore` 에 들어 있어 깃에 올라가지 않습니다.

### SMTP 를 설정하지 않으면

메일 대신 **서버 로그**에 코드가 찍힙니다:

```bash
grep 인증코드 ~/work/logs/findapp.log | tail -3
```

팀원끼리 시험할 때만 `DEV_SHOW_CODE=1` 을 주고 서버를 띄우면 인증 화면에 코드가 같이 보입니다.
이 상태에서는 누구나 남의 학교 이메일로 가입할 수 있으므로 **공개 시연 때는 쓰지 마세요.**

### 제한

| 항목 | 값 |
|---|---|
| 인증 코드 유효 시간 | 10분 |
| 같은 이메일로 코드 다시 받기 | 60초에 한 번 |
| 코드 틀릴 수 있는 횟수 | 5번 (넘으면 코드를 다시 받아야 함) |
| 로그인 시도 | 같은 학번 10분에 10번, 같은 IP 5분에 30번 |
| 로그인 유지 | 30일 |

Gmail 자체에도 하루 발송량 제한이 있습니다.

---

## 4. 실습 서버에 띄우기

`~/work/실습서버사용방법.txt` 기준입니다.

```bash
cd ~/work/"AI 챌린지"
mkdir -p ~/work/logs
nohup uvicorn server:app --host 0.0.0.0 --port 6000 > ~/work/logs/findapp.log 2>&1 &
```

- 공개 주소: `https://ahnbi4.suwon.ac.kr:5400/<아이디>/` (데모: 끝에 `?demo=1`)
- 끄기: `pkill -f "uvicorn server:app"`
- 실습 서버는 최대 3일, 또는 3시간 동안 활동이 없으면 꺼집니다. 발표·시연 전에 서버와 앱을 다시 켜세요.
  `data/` 는 `~/work` 안에 있어서 서버가 꺼져도 남습니다.
- 앱의 모든 주소는 상대경로(`api/…`, `uploads/…`)라서 `/<아이디>/` 아래에서도 그대로 동작합니다.

---

## 5. 문제 해결

### 인증 메일이 안 와요

- 서버 로그에 `인증 메일 발송 실패` 가 있는지 보세요. SMTP 주소·포트·앱 비밀번호를 확인합니다.
- `[인증코드] … (SMTP 미설정…)` 줄이 있으면 SMTP 환경변수가 서버에 전달되지 않은 것입니다. `export` 한 같은 셸에서 서버를 띄웠는지 확인하세요.
- 학교 메일의 스팸함도 확인하세요.

### "로그인이 풀렸어요" 가 떠요

로그인 토큰이 만료(30일)됐거나 DB(`data/`)를 지운 경우입니다. 다시 로그인하면 됩니다.

### 채팅 메시지가 늦게 와요

채팅 화면이 열려 있을 때 2.5초마다, 그 밖에는 15초마다 새 메시지를 확인합니다 (`index.html` 의 `CHAT_POLL_MS`, `startRoomPoll`).

### 사진이 안 올라가요

서버는 8MB 이하의 이미지(JPEG·PNG·WebP 등)만 받습니다. 서버 로그의 오류 메시지를 확인하세요.

---

## 6. Supabase 로 운영하기

앱은 Supabase 테이블을 직접 건드리지 않고 `supabase/schema.sql` 의 함수(rpc)만 부릅니다.
함수 안에서 로그인한 사람을 확인하므로 남의 글 수정·남의 채팅 읽기 등은 DB 가 막습니다 (우리 서버와 같은 규칙).
채팅 새 메시지는 Supabase Realtime 으로 바로 받습니다.

### (1) 프로젝트 만들기

supabase.com → **New project** → Region: **Northeast Asia (Seoul)**.
이전 `main` 브랜치 방식의 테이블(`users`, `posts` …)이 있는 프로젝트라면 새 프로젝트를 쓰세요 (schema.sql 이 멈추고 알려 줍니다).

### (2) SQL 실행

**SQL Editor** 에서 차례로 실행합니다.
1. [`supabase/schema.sql`](supabase/schema.sql) 전체 — 테이블·보안 규칙·함수·Realtime·사진 버킷(`post-images`)
2. [`supabase/seed.sql`](supabase/seed.sql) — 샘플 게시물 7개·매너 평가 10개·자동 답장 (한 번만)
3. [`supabase/support.sql`](supabase/support.sql) — 고객센터(문의 접수·답변) 테이블·함수·Realtime. 이미 만든 프로젝트에도 이 파일만 한 번 실행하면 됨
   - 답변하기: **Table Editor** → `inquiries` → 해당 행의 `reply` 칸에 답변 입력 → 저장하면 상태가 `answered` 로 바뀌고 사용자 앱에 바로 표시됨

### (3) 이메일 인증 켜기

**Authentication** → **Sign In / Providers** → **Email**
- **Confirm email**: ON
- **Email OTP Length**: **6** (앱이 6자리 코드를 받음)

**Authentication** → **Emails** → **Templates** → **Confirm signup** 을 아래로 바꿉니다 (기본 템플릿은 링크만 보내서 코드가 안 나옴).

- Subject: `[찾았대] 회원가입 인증번호`
- Body:

```html
<h2>찾았대 학교 이메일 인증</h2>
<p>아래 인증 코드를 찾았대 앱에 입력해 주세요.</p>
<p style="font-size:28px;font-weight:bold;letter-spacing:6px">{{ .Token }}</p>
<p>본인이 가입하지 않았다면 이 메일은 무시하세요.</p>
```

### (4) 메일 발송 서버(SMTP) — 필수

Supabase 기본 메일 서버는 **프로젝트 팀원 이메일로만, 시간당 2통**만 보냅니다. 학생들 학교 메일로 보내려면
**Authentication** → **Emails** → **SMTP Settings** 에서 직접 연결합니다 (3장의 Gmail 앱 비밀번호와 같은 값:
Host `smtp.gmail.com`, Port `587`, Username·Sender = 발송용 Gmail, Password = 앱 비밀번호).
이어서 **Authentication** → **Rate Limits** 에서 시간당 이메일 수와 가입·로그인 횟수를 시연 인원에 맞게 늘립니다
(같은 학교 와이파이에서 한꺼번에 가입하면 IP 하나로 보입니다).

### (5) 앱에 연결

**Project Settings** → **API** 의 Project URL 과 anon public 키를 `index.html` 에 넣습니다.

```javascript
var SUPABASE_URL  = 'https://abcdefghijkl.supabase.co';
var SUPABASE_ANON = 'eyJhbGciOi...';
```

anon 키는 공개돼도 되는 키입니다 (권한은 schema.sql 의 규칙이 정함). **service_role 키는 절대 넣지 마세요.**

### (6) 확인

- **Database** → **Publications** → `supabase_realtime` 에 `chat_messages` 가 있는지 (schema.sql 이 넣음)
- **Storage** 에 `post-images` 버킷(Public)이 있는지
- 학교 이메일로 가입 → 메일의 6자리 코드 입력 → 학번으로 로그인 → 다른 브라우저에서 다른 계정으로 채팅

### 알아 둘 점

- Supabase 무료 플랜은 오래 사용하지 않으면 프로젝트가 일시 정지됩니다. 시연 전에 대시보드에서 켜져 있는지 확인하세요.
- 사진은 Storage 의 `post-images/<사용자 id>/` 폴더에 올라가고, 본인 폴더에만 올리고 지울 수 있습니다.
- 학교 이메일 도메인을 바꾸려면 `schema.sql` 의 `check_school_signup()` 과 `index.html` 의 `SCHOOL_EMAIL_DOMAIN` 을 함께 바꾸세요.
- `samples.json` 을 바꾸면 `seed.sql` 도 다시 만들어야 합니다.
