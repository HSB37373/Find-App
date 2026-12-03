-- ══════════════════════════════════════════════════════════════════════
-- 찾았대 — Supabase 스키마 (회원가입·게시판·1:1 채팅·매너 평가·사진)
--
-- Supabase Dashboard › SQL Editor 에 이 파일 전체를 붙여넣고 Run 하세요. 여러 번 실행해도 됩니다.
-- 처음 한 번은 이어서 supabase/seed.sql (샘플 데이터) 도 실행하세요.
-- 설정 순서 전체는 SETUP.md 의 'Supabase 로 운영하기' 를 보세요.
--
-- 설계
--   · 앱은 테이블을 직접 읽고 쓰지 않고 아래 함수(rpc)만 부릅니다. 함수 안에서 로그인한 사람
--     (auth.uid())을 확인하고 규칙을 지킵니다 — 서버 버전(backend.py)과 같은 규칙.
--   · 모든 테이블은 RLS 를 켜고 직접 접근을 막았습니다. 채팅 메시지 '읽기'만 예외로,
--     그 방의 두 사람에게만 열어 Realtime 으로 새 메시지를 바로 받게 했습니다.
--   · 오류는 errcode 'PT400'·'PT401'·'PT403'·'PT404'·'PT409'·'PT429' + 한국어 메시지로 내고,
--     앱은 메시지를 그대로 보여 줍니다 (PostgREST 는 PTxxx 를 HTTP xxx 로 돌려줌).
--   · 학교 이메일 도메인 'suwon.ac.kr' 을 바꾸려면 check_school_signup() 과 index.html 의
--     SCHOOL_EMAIL_DOMAIN 을 함께 바꾸세요.
-- ══════════════════════════════════════════════════════════════════════

-- 예전 main 브랜치 방식의 테이블(users·posts·chat_messages, 비밀번호 평문)이 있으면 멈춤
do $$
begin
  if exists (select 1 from information_schema.tables where table_schema = 'public' and table_name = 'posts')
     and not exists (select 1 from information_schema.columns
                     where table_schema = 'public' and table_name = 'posts' and column_name = 'author_id') then
    raise exception '예전 방식의 posts 테이블이 있습니다. 새 Supabase 프로젝트에서 실행하거나, 예전 테이블(users, posts, chat_messages, reviews)을 지운 뒤 실행하세요.';
  end if;
end $$;


-- ── 테이블 ────────────────────────────────────────────────────────────
create table if not exists public.profiles (
  id          uuid primary key,                 -- auth.users.id (샘플 글쓴이는 임의 uuid)
  student_id  text not null unique,             -- 학번 = 로그인 아이디
  nickname    text not null unique,
  is_sample   boolean not null default false,   -- 샘플 글쓴이 (로그인 불가, 자동 답장)
  created_at  timestamptz not null default now()
);

create table if not exists public.posts (
  id            bigint generated always as identity primary key,
  author_id     uuid not null references public.profiles (id) on delete cascade,
  type          text not null check (type in ('lost', 'found')),
  title         text not null,
  category      text not null,
  location      text not null,
  date          date not null,
  description   text not null default '',
  status        text not null default 'active' check (status in ('active', 'resolved')),
  resolved_with uuid references public.profiles (id) on delete set null,   -- 해결을 도와준 사람
  views         integer not null default 0,
  img           text,                                                      -- Storage 공개 주소 또는 images/…
  coords        jsonb,                                                     -- {lat,lng,addr,detail}
  univ          text not null default '수원대학교',
  created_at    timestamptz not null default now()
);

create table if not exists public.post_likes (
  post_id    bigint not null references public.posts (id) on delete cascade,
  user_id    uuid not null references public.profiles (id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (post_id, user_id)
);

create table if not exists public.post_views (
  post_id bigint not null references public.posts (id) on delete cascade,
  user_id uuid not null references public.profiles (id) on delete cascade,
  primary key (post_id, user_id)
);

-- 게시물 하나에 문의한 사람마다 방 하나 (글쓴이 ↔ 문의한 사람)
create table if not exists public.chat_rooms (
  id           bigint generated always as identity primary key,
  post_id      bigint not null references public.posts (id) on delete cascade,
  owner_id     uuid not null references public.profiles (id) on delete cascade,   -- 글쓴이
  guest_id     uuid not null references public.profiles (id) on delete cascade,   -- 문의한 사람
  owner_read   bigint not null default 0,          -- 마지막으로 읽은 메시지 id
  guest_read   bigint not null default 0,
  owner_hidden boolean not null default false,     -- 채팅방 나가기 (새 메시지가 오면 다시 보임)
  guest_hidden boolean not null default false,
  created_at   timestamptz not null default now(),
  unique (post_id, guest_id)
);

create table if not exists public.chat_messages (
  id         bigint generated always as identity primary key,
  room_id    bigint not null references public.chat_rooms (id) on delete cascade,
  sender_id  uuid not null references public.profiles (id) on delete cascade,
  body       text not null,
  created_at timestamptz not null default now()
);
alter table public.chat_messages add column if not exists img text;   -- 사진 메시지 (post-images 버킷의 공개 주소)
create index if not exists chat_messages_room on public.chat_messages (room_id, id);

create table if not exists public.reviews (
  id         bigint generated always as identity primary key,
  post_id    bigint references public.posts (id) on delete set null,
  from_id    uuid not null references public.profiles (id) on delete cascade,
  to_id      uuid not null references public.profiles (id) on delete cascade,
  good_tags  text[] not null default '{}',
  bad_tags   text[] not null default '{}',
  comment    text,
  returned   boolean not null default false,       -- to 가 물건을 찾아준 사람인지
  created_at timestamptz not null default now(),
  unique (post_id, from_id, to_id)
);

-- 샘플 글쓴이 자동 답장: post_title 이 게시물 제목이면 순서대로, '*' 는 무작위 답 후보
create table if not exists public.sample_replies (
  post_title text not null,
  seq        integer not null,
  body       text not null,
  primary key (post_title, seq)
);

-- 모든 테이블: RLS 켜고 직접 접근 막기 (함수만 사용)
alter table public.profiles       enable row level security;
alter table public.posts          enable row level security;
alter table public.post_likes     enable row level security;
alter table public.post_views     enable row level security;
alter table public.chat_rooms     enable row level security;
alter table public.chat_messages  enable row level security;
alter table public.reviews        enable row level security;
alter table public.sample_replies enable row level security;
revoke all on table public.profiles, public.posts, public.post_likes, public.post_views, public.chat_rooms,
                    public.chat_messages, public.reviews, public.sample_replies from anon, authenticated;


-- ── 공통 도구 ─────────────────────────────────────────────────────────
-- 로그인한 사용자 id (프로필이 없으면 로그인 안 한 것으로 봄)
create or replace function public._me()
returns uuid language plpgsql stable security definer set search_path = '' as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null or not exists (select 1 from public.profiles where id = uid) then
    raise exception using errcode = 'PT401', message = '로그인이 필요해요';
  end if;
  return uid;
end $$;

create or replace function public._post_json(p public.posts)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'id', p.id, 'type', p.type, 'title', p.title, 'category', p.category, 'location', p.location,
    'date', p.date, 'desc', p.description, 'status', p.status, 'views', p.views, 'img', p.img,
    'coords', p.coords, 'univ', p.univ, 'created_at', p.created_at,
    'author', (select nickname from public.profiles where id = p.author_id),
    'resolved_with', (select nickname from public.profiles where id = p.resolved_with),
    'likes', coalesce((select jsonb_agg(pr.nickname order by l.created_at)
                       from public.post_likes l join public.profiles pr on pr.id = l.user_id
                       where l.post_id = p.id), '[]'::jsonb));
$$;

-- 앱이 보낸 게시물 값 검사 · 정리
create or replace function public._clean_post(p jsonb)
returns jsonb language plpgsql stable set search_path = '' as $$
declare
  t     text  := p ->> 'type';
  title text  := left(btrim(coalesce(p ->> 'title', '')), 50);
  cat   text  := p ->> 'category';
  loc   text  := left(btrim(coalesce(p ->> 'location', '')), 120);
  d     text  := p ->> 'date';
  descr text  := left(btrim(coalesce(p ->> 'desc', '')), 300);
  img   text  := nullif(p ->> 'img', '');
  c     jsonb := nullif(p -> 'coords', 'null'::jsonb);
begin
  if t is null or t not in ('lost', 'found') then
    raise exception using errcode = 'PT400', message = '분실물·습득물 중에서 골라 주세요.';
  end if;
  if title = '' then
    raise exception using errcode = 'PT400', message = '물품명을 입력해 주세요.';
  end if;
  if cat is null or cat not in ('전자기기', '가방/지갑', '카드/신분증', '의류', '문구류', '스포츠용품', '기타') then
    raise exception using errcode = 'PT400', message = '카테고리를 골라 주세요.';
  end if;
  begin
    perform d::date;
  exception when others then
    raise exception using errcode = 'PT400', message = '날짜를 골라 주세요.';
  end;
  if d is null or d !~ '^\d{4}-\d{2}-\d{2}$' then
    raise exception using errcode = 'PT400', message = '날짜를 골라 주세요.';
  end if;
  if t = 'found' and c is null then
    raise exception using errcode = 'PT400', message = '주운 위치를 지도에 핀으로 찍어 주세요.';
  end if;
  if c is not null then
    if jsonb_typeof(c -> 'lat') is distinct from 'number' or jsonb_typeof(c -> 'lng') is distinct from 'number'
       or abs((c ->> 'lat')::float8) > 90 or abs((c ->> 'lng')::float8) > 180 then
      raise exception using errcode = 'PT400', message = '지도 위치가 올바르지 않아요.';
    end if;
    c := jsonb_build_object('lat', (c ->> 'lat')::float8, 'lng', (c ->> 'lng')::float8,
                            'addr', left(coalesce(c ->> 'addr', ''), 200), 'detail', left(coalesce(c ->> 'detail', ''), 50));
  end if;
  -- 사진: 이 프로젝트 Storage(post-images 버킷)의 공개 주소이거나 앱에 들어 있는 샘플 사진만
  if img is not null
     and img !~ '^https://[a-z0-9-]+\.supabase\.co/storage/v1/object/public/post-images/[0-9a-f-]{36}/[A-Za-z0-9._-]+$'
     and img !~ '^images/[A-Za-z0-9._-]+\.(jpg|jpeg|png|webp)$' then
    raise exception using errcode = 'PT400', message = '사진 주소가 올바르지 않아요.';
  end if;
  return jsonb_build_object('type', t, 'title', title, 'category', cat, 'location', coalesce(nullif(loc, ''), '위치 미입력'),
                            'date', d, 'desc', descr, 'img', img, 'coords', c);
end $$;

-- Storage 사진은 올린 사람 본인 폴더(<내 id>/…)의 것만 쓸 수 있음
create or replace function public._check_img(img text, me uuid)
returns void language plpgsql immutable set search_path = '' as $$
begin
  if img like '%/storage/v1/object/public/post-images/%'
     and position('/post-images/' || me::text || '/' in img) = 0 then
    raise exception using errcode = 'PT403', message = '내가 올린 사진만 쓸 수 있어요.';
  end if;
end $$;

create or replace function public._own_post(p_id bigint, me uuid)
returns public.posts language plpgsql security definer set search_path = '' as $$
declare
  p public.posts;
begin
  select * into p from public.posts where id = p_id for update;
  if not found then
    raise exception using errcode = 'PT404', message = '게시물을 찾을 수 없어요.';
  end if;
  if p.author_id <> me then
    raise exception using errcode = 'PT403', message = '내 게시물만 바꿀 수 있어요.';
  end if;
  return p;
end $$;


-- ── 회원가입 · 로그인 ─────────────────────────────────────────────────
-- 가입 요청 검사: 학교 이메일 · 학번 형식 · 닉네임. 학교 메일이 아니면 계정도 안 만들어지고 메일도 안 나감
create or replace function public.check_school_signup()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  sid  text := btrim(coalesce(new.raw_user_meta_data ->> 'student_id', ''));
  nick text := btrim(coalesce(new.raw_user_meta_data ->> 'nickname', ''));
begin
  if lower(coalesce(split_part(new.email, '@', 2), '')) <> 'suwon.ac.kr' then
    raise exception '학교 이메일(@suwon.ac.kr)로만 가입할 수 있습니다';
  end if;
  if sid !~ '^[0-9]{6,12}$' then
    raise exception '학번 형식이 올바르지 않습니다';
  end if;
  if nick !~ '^[0-9A-Za-z가-힣_]{2,12}$' then
    raise exception '닉네임은 한글·영문·숫자 2~12자여야 합니다';
  end if;
  return new;
end $$;

drop trigger if exists check_school_signup on auth.users;
create trigger check_school_signup before insert on auth.users
  for each row execute function public.check_school_signup();

-- 이메일 인증을 마친 순간 프로필 생성 → 인증 전에는 학번·닉네임을 차지하지 않음
create or replace function public.create_profile_on_confirm()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, student_id, nickname)
  values (new.id, btrim(new.raw_user_meta_data ->> 'student_id'), btrim(new.raw_user_meta_data ->> 'nickname'))
  on conflict (id) do nothing;
  return new;
exception when unique_violation then
  raise exception '이미 가입된 학번 또는 닉네임입니다';
end $$;

drop trigger if exists create_profile_on_confirm on auth.users;
create trigger create_profile_on_confirm after update of email_confirmed_at on auth.users
  for each row when (old.email_confirmed_at is null and new.email_confirmed_at is not null)
  execute function public.create_profile_on_confirm();

drop trigger if exists create_profile_on_signup on auth.users;   -- 이메일 인증을 꺼 둔 프로젝트용
create trigger create_profile_on_signup after insert on auth.users
  for each row when (new.email_confirmed_at is not null)
  execute function public.create_profile_on_confirm();

-- 계정을 지우면 프로필(과 그 사람의 글·채팅)도 지움
create or replace function public.delete_profile_on_user_delete()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  delete from public.profiles where id = old.id;
  return old;
end $$;

drop trigger if exists delete_profile_on_user_delete on auth.users;
create trigger delete_profile_on_user_delete after delete on auth.users
  for each row execute function public.delete_profile_on_user_delete();

-- 학번 → 가입한 이메일 (Supabase Auth 는 이메일로 로그인하므로)
create or replace function public.login_email(sid text)
returns text language sql stable security definer set search_path = '' as $$
  select u.email from public.profiles p join auth.users u on u.id = p.id
  where p.student_id = btrim(sid) and not p.is_sample;
$$;

-- 가입 전 중복 확인
create or replace function public.signup_check(sid text, nick text, mail text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'sid',   exists (select 1 from public.profiles where student_id = btrim(sid)),
    'nick',  exists (select 1 from public.profiles where nickname = btrim(nick)),
    'email', exists (select 1 from auth.users where lower(email) = lower(btrim(mail)) and email_confirmed_at is not null));
$$;

-- 내 프로필 (로그인 안 했거나 프로필이 없으면 null)
create or replace function public.my_profile()
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('id', id, 'nickname', nickname) from public.profiles where id = auth.uid();
$$;

create or replace function public.user_exists(p_nick text)
returns boolean language plpgsql stable security definer set search_path = '' as $$
begin
  perform public._me();
  return exists (select 1 from public.profiles where nickname = btrim(p_nick));
end $$;


-- ── 게시판 ────────────────────────────────────────────────────────────
create or replace function public.list_posts(p_univ text default '수원대학교')
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
  perform public._me();
  return coalesce((select jsonb_agg(public._post_json(p) order by p.id desc) from public.posts p where p.univ = p_univ),
                  '[]'::jsonb);
end $$;

create or replace function public.create_post(p jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  v jsonb := public._clean_post(p);
  new_id bigint;
begin
  if (select count(*) from public.posts where author_id = me and created_at > now() - interval '10 minutes') >= 10 then
    raise exception using errcode = 'PT429', message = '게시물을 너무 자주 올렸어요. 잠시 후 다시 시도해 주세요.';
  end if;
  perform public._check_img(v ->> 'img', me);
  insert into public.posts (author_id, type, title, category, location, date, description, img, coords)
  values (me, v ->> 'type', v ->> 'title', v ->> 'category', v ->> 'location', (v ->> 'date')::date,
          v ->> 'desc', v ->> 'img', v -> 'coords')
  returning id into new_id;
  return (select public._post_json(x) from public.posts x where x.id = new_id);
end $$;

-- 돌려주는 값: {post, old_img} — 사진을 바꿨으면 앱이 old_img 파일을 Storage 에서 지움
create or replace function public.update_post(p_id bigint, p jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  v jsonb := public._clean_post(p);
  old public.posts := public._own_post(p_id, me);
begin
  if (v ->> 'img') is distinct from old.img then
    perform public._check_img(v ->> 'img', me);
  end if;
  update public.posts set type = v ->> 'type', title = v ->> 'title', category = v ->> 'category',
         location = v ->> 'location', date = (v ->> 'date')::date, description = v ->> 'desc',
         img = v ->> 'img', coords = v -> 'coords'
  where id = p_id;
  return jsonb_build_object('post', (select public._post_json(x) from public.posts x where x.id = p_id), 'old_img', old.img);
end $$;

-- 돌려주는 값: {img} — 앱이 Storage 의 사진 파일을 지움
create or replace function public.delete_post(p_id bigint)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  old public.posts := public._own_post(p_id, public._me());
begin
  delete from public.posts where id = p_id;
  return jsonb_build_object('img', old.img);
end $$;

create or replace function public.set_post_status(p_id bigint, p_status text, p_helper text default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  helper uuid;
begin
  perform public._own_post(p_id, me);
  if p_status not in ('active', 'resolved') then
    raise exception using errcode = 'PT400', message = '상태가 올바르지 않아요.';
  end if;
  if p_status = 'resolved' and nullif(btrim(p_helper), '') is not null then
    select id into helper from public.profiles where nickname = btrim(p_helper);
    if helper is null then
      raise exception using errcode = 'PT400', message = '가입하지 않은 닉네임이에요.';
    end if;
    if helper = me then
      raise exception using errcode = 'PT400', message = '본인은 고를 수 없어요.';
    end if;
  end if;
  update public.posts set status = p_status, resolved_with = helper where id = p_id;
  return (select public._post_json(x) from public.posts x where x.id = p_id);
end $$;

-- 좋아요 누르기/취소 → 좋아요 누른 닉네임 목록
create or replace function public.toggle_like(p_id bigint)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  if not exists (select 1 from public.posts where id = p_id) then
    raise exception using errcode = 'PT404', message = '게시물을 찾을 수 없어요.';
  end if;
  insert into public.post_likes (post_id, user_id) values (p_id, me) on conflict do nothing;
  if not found then
    delete from public.post_likes where post_id = p_id and user_id = me;
  end if;
  return (select public._post_json(x) -> 'likes' from public.posts x where x.id = p_id);
end $$;

-- 조회수: 한 사람당 한 번만
create or replace function public.add_view(p_id bigint)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  v integer;
begin
  insert into public.post_views (post_id, user_id)
  select p_id, me where exists (select 1 from public.posts where id = p_id)
  on conflict do nothing;
  if found then
    update public.posts set views = views + 1 where id = p_id;
  end if;
  select views into v from public.posts where id = p_id;
  if v is null then
    raise exception using errcode = 'PT404', message = '게시물을 찾을 수 없어요.';
  end if;
  return v;
end $$;

-- 내 게시물에 채팅을 건 사람들 (해결됨으로 바꿀 때 도와준 사람 고르기)
create or replace function public.post_partners(p_id bigint)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  if not exists (select 1 from public.posts where id = p_id and author_id = me) then
    raise exception using errcode = 'PT403', message = '내 게시물만 볼 수 있어요.';
  end if;
  return coalesce((select jsonb_agg(pr.nickname order by r.id)
                   from public.chat_rooms r join public.profiles pr on pr.id = r.guest_id
                   where r.post_id = p_id
                     and exists (select 1 from public.chat_messages m where m.room_id = r.id and m.sender_id = r.guest_id)),
                  '[]'::jsonb);
end $$;


-- ── 매너 평가 ─────────────────────────────────────────────────────────
create or replace function public._review_json(r public.reviews)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('id', r.id, 'post_id', r.post_id,
    'from_user', (select nickname from public.profiles where id = r.from_id),
    'to_user', (select nickname from public.profiles where id = r.to_id),
    'good_tags', to_jsonb(r.good_tags), 'bad_tags', to_jsonb(r.bad_tags),
    'comment', r.comment, 'returned', r.returned);
$$;

create or replace function public.list_reviews()
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
  perform public._me();
  return coalesce((select jsonb_agg(public._review_json(r) order by r.id desc) from public.reviews r), '[]'::jsonb);
end $$;

-- 해결된 거래의 두 사람(글쓴이 ↔ 도와준 사람)끼리만, 서로 한 번씩
create or replace function public.create_review(p_post bigint, p_to text, p_good text[], p_bad text[], p_comment text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  p public.posts;
  to_id uuid;
  good text[] := coalesce((select array_agg(left(btrim(t), 30)) from unnest(p_good) t where btrim(t) <> ''), '{}');
  bad  text[] := coalesce((select array_agg(left(btrim(t), 30)) from unnest(p_bad) t where btrim(t) <> ''), '{}');
  new_id bigint;
begin
  if (cardinality(good) > 0) = (cardinality(bad) > 0) then
    raise exception using errcode = 'PT400', message = '항목을 하나 이상 골라주세요.';
  end if;
  select * into p from public.posts where id = p_post;
  if not found or p.status <> 'resolved' or p.resolved_with is null then
    raise exception using errcode = 'PT400', message = '해결된 거래에만 평가를 남길 수 있어요.';
  end if;
  select id into to_id from public.profiles where nickname = btrim(p_to);
  if not ((me = p.author_id and to_id = p.resolved_with) or (me = p.resolved_with and to_id = p.author_id)) then
    raise exception using errcode = 'PT403', message = '이 거래의 상대에게만 평가를 남길 수 있어요.';
  end if;
  begin
    insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned)
    values (p.id, me, to_id, good[1:10], bad[1:10], nullif(left(btrim(coalesce(p_comment, '')), 100), ''),
            -- 물건을 찾아준 사람: 분실물이면 도와준 사람, 습득물이면 글쓴이
            to_id = case when p.type = 'lost' then p.resolved_with else p.author_id end)
    returning id into new_id;
  exception when unique_violation then
    raise exception using errcode = 'PT409', message = '이미 평가를 남겼어요.';
  end;
  return (select public._review_json(r) from public.reviews r where r.id = new_id);
end $$;


-- ── 1:1 채팅 ──────────────────────────────────────────────────────────
create or replace function public._room_json(r public.chat_rooms, me uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'id', r.id, 'post_id', r.post_id,
    'role', case when r.owner_id = me then 'owner' else 'guest' end,
    'other', (select nickname from public.profiles
              where id = case when r.owner_id = me then r.guest_id else r.owner_id end),
    'last', (select jsonb_build_object('id', m.id, 'from', pr.nickname, 'text', m.body, 'img', m.img, 'created_at', m.created_at)
             from public.chat_messages m join public.profiles pr on pr.id = m.sender_id
             where m.room_id = r.id order by m.id desc limit 1),
    'unread', (select count(*) from public.chat_messages m
               where m.room_id = r.id and m.sender_id <> me
                 and m.id > case when r.owner_id = me then r.owner_read else r.guest_read end));
$$;

create or replace function public._my_room(p_room bigint, me uuid)
returns public.chat_rooms language plpgsql stable security definer set search_path = '' as $$
declare
  r public.chat_rooms;
begin
  select * into r from public.chat_rooms where id = p_room;
  if not found or me not in (r.owner_id, r.guest_id) then
    raise exception using errcode = 'PT404', message = '채팅방을 찾을 수 없어요.';
  end if;
  return r;
end $$;

-- Realtime 용: 이 방의 두 사람인지 (채팅 메시지 읽기 정책에서 사용)
create or replace function public._in_room(p_room bigint)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.chat_rooms
                 where id = p_room and (select auth.uid()) in (owner_id, guest_id));
$$;

-- 게시물의 '채팅하기' → 방을 열거나 만든다
create or replace function public.open_room(p_post bigint)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  p public.posts;
  r public.chat_rooms;
begin
  select * into p from public.posts where id = p_post;
  if not found then
    raise exception using errcode = 'PT404', message = '게시물을 찾을 수 없어요.';
  end if;
  if p.author_id = me then
    raise exception using errcode = 'PT400', message = '내 게시물에는 채팅할 수 없어요';
  end if;
  insert into public.chat_rooms (post_id, owner_id, guest_id) values (p.id, p.author_id, me)
  on conflict (post_id, guest_id) do update set guest_hidden = false
  returning * into r;
  return public._room_json(r, me);
end $$;

-- 내가 글쓴이거나 문의한 사람인 방 중 메시지가 있는 방 (나간 방 제외), 최근 메시지 순
create or replace function public.list_rooms()
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  return coalesce((
    select jsonb_agg(public._room_json(r, me) order by (select max(id) from public.chat_messages m where m.room_id = r.id) desc)
    from public.chat_rooms r
    where ((r.owner_id = me and not r.owner_hidden) or (r.guest_id = me and not r.guest_hidden))
      and exists (select 1 from public.chat_messages m where m.room_id = r.id)), '[]'::jsonb);
end $$;

create or replace function public.room_messages(p_room bigint, p_after bigint default 0)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  perform public._my_room(p_room, me);
  return coalesce((
    select jsonb_agg(jsonb_build_object('id', x.id, 'from', x.nickname, 'text', x.body, 'img', x.img, 'created_at', x.created_at) order by x.id)
    from (select m.id, pr.nickname, m.body, m.img, m.created_at
          from public.chat_messages m join public.profiles pr on pr.id = m.sender_id
          where m.room_id = p_room and m.id > coalesce(p_after, 0)
          order by m.id limit 500) x), '[]'::jsonb);
end $$;

create or replace function public.send_message(p_room bigint, p_text text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  r public.chat_rooms := public._my_room(p_room, me);
  t text := left(btrim(coalesce(p_text, '')), 1000);
  m public.chat_messages;
  n integer;
  title text;
  reply text;
begin
  if t = '' then
    raise exception using errcode = 'PT400', message = '메시지를 입력해 주세요.';
  end if;
  if (select count(*) from public.chat_messages where sender_id = me and created_at > now() - interval '1 minute') >= 30 then
    raise exception using errcode = 'PT429', message = '메시지를 너무 빨리 보내고 있어요.';
  end if;
  insert into public.chat_messages (room_id, sender_id, body) values (p_room, me, t) returning * into m;
  update public.chat_rooms set owner_hidden = false, guest_hidden = false,
         owner_read = case when owner_id = me then m.id else owner_read end,
         guest_read = case when guest_id = me then m.id else guest_read end
  where id = p_room;
  -- 샘플 글쓴이에게 보낸 메시지에는 정해 둔 답을 자동으로 (시연용)
  if me = r.guest_id and (select is_sample from public.profiles where id = r.owner_id) then
    select count(*) into n from public.chat_messages where room_id = p_room and sender_id = me;
    select p.title into title from public.posts p where p.id = r.post_id;
    if exists (select 1 from public.sample_replies where post_title = title) then
      select body into reply from public.sample_replies where post_title = title and seq = n;
    else
      select body into reply from public.sample_replies where post_title = '*' order by random() limit 1;
    end if;
    if reply is not null then
      insert into public.chat_messages (room_id, sender_id, body) values (p_room, r.owner_id, reply);
      -- 답장했으니 내 메시지는 '읽음'
      update public.chat_rooms set owner_read = greatest(owner_read, m.id) where id = p_room;
    end if;
  end if;
  return jsonb_build_object('id', m.id, 'from', (select nickname from public.profiles where id = me),
                            'text', m.body, 'created_at', m.created_at);
end $$;

create or replace function public.mark_read(p_room bigint, p_last bigint)
returns void language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  perform public._my_room(p_room, me);
  update public.chat_rooms
  set owner_read = case when owner_id = me then greatest(owner_read, p_last) else owner_read end,
      guest_read = case when guest_id = me then greatest(guest_read, p_last) else guest_read end
  where id = p_room;
end $$;

-- 사진 보내기: 앱이 먼저 Storage(post-images/<내 id>/…)에 올리고 그 공개 주소를 보낸다
create or replace function public.send_image(p_room bigint, p_img text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  r public.chat_rooms := public._my_room(p_room, me);
  m public.chat_messages;
begin
  if coalesce(p_img, '') !~ ('^https://[a-z0-9-]+\.supabase\.co/storage/v1/object/public/post-images/'
                             || me::text || '/[A-Za-z0-9._-]+$') then
    raise exception using errcode = 'PT400', message = '사진 주소가 올바르지 않아요.';
  end if;
  if (select count(*) from public.chat_messages where sender_id = me and created_at > now() - interval '1 minute') >= 30 then
    raise exception using errcode = 'PT429', message = '메시지를 너무 빨리 보내고 있어요.';
  end if;
  insert into public.chat_messages (room_id, sender_id, body, img) values (p_room, me, '', p_img) returning * into m;
  update public.chat_rooms set owner_hidden = false, guest_hidden = false,
         owner_read = case when owner_id = me then m.id else owner_read end,
         guest_read = case when guest_id = me then m.id else guest_read end
  where id = p_room;
  -- 샘플 글쓴이(시연용)는 사진을 바로 본 것으로
  if me = r.guest_id and (select is_sample from public.profiles where id = r.owner_id) then
    update public.chat_rooms set owner_read = greatest(owner_read, m.id) where id = p_room;
  end if;
  return jsonb_build_object('id', m.id, 'from', (select nickname from public.profiles where id = me),
                            'text', m.body, 'img', m.img, 'created_at', m.created_at);
end $$;

-- 상대가 마지막으로 읽은 메시지 id → 내 메시지의 '전송됨 / 읽음' 표시
create or replace function public.room_read(p_room bigint)
returns bigint language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := public._me();
  r public.chat_rooms := public._my_room(p_room, me);
begin
  return case when r.owner_id = me then r.guest_read else r.owner_read end;
end $$;

create or replace function public.leave_room(p_room bigint)
returns void language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
begin
  perform public._my_room(p_room, me);
  update public.chat_rooms
  set owner_hidden = owner_hidden or owner_id = me, guest_hidden = guest_hidden or guest_id = me
  where id = p_room;
end $$;


-- ── 함수 실행 권한 ────────────────────────────────────────────────────
-- 내부용(_로 시작)과 트리거 함수는 앱에서 부를 수 없게
revoke all on function public._me(), public._post_json(public.posts), public._clean_post(jsonb),
  public._check_img(text, uuid), public._own_post(bigint, uuid), public._review_json(public.reviews),
  public._room_json(public.chat_rooms, uuid), public._my_room(bigint, uuid),
  public.check_school_signup(), public.create_profile_on_confirm(), public.delete_profile_on_user_delete()
  from public, anon, authenticated;
-- 로그인 전에도 쓰는 것
revoke all on function public.login_email(text), public.signup_check(text, text, text), public.my_profile() from public;
grant execute on function public.login_email(text), public.signup_check(text, text, text), public.my_profile()
  to anon, authenticated;
-- 로그인한 사람만
revoke all on function public.user_exists(text), public.list_posts(text), public.create_post(jsonb),
  public.update_post(bigint, jsonb), public.delete_post(bigint), public.set_post_status(bigint, text, text),
  public.toggle_like(bigint), public.add_view(bigint), public.post_partners(bigint), public.list_reviews(),
  public.create_review(bigint, text, text[], text[], text), public.open_room(bigint), public.list_rooms(),
  public.room_messages(bigint, bigint), public.send_message(bigint, text), public.mark_read(bigint, bigint),
  public.room_read(bigint), public.send_image(bigint, text), public.leave_room(bigint), public._in_room(bigint)
  from public, anon;
grant execute on function public.user_exists(text), public.list_posts(text), public.create_post(jsonb),
  public.update_post(bigint, jsonb), public.delete_post(bigint), public.set_post_status(bigint, text, text),
  public.toggle_like(bigint), public.add_view(bigint), public.post_partners(bigint), public.list_reviews(),
  public.create_review(bigint, text, text[], text[], text), public.open_room(bigint), public.list_rooms(),
  public.room_messages(bigint, bigint), public.send_message(bigint, text), public.mark_read(bigint, bigint),
  public.room_read(bigint), public.send_image(bigint, text), public.leave_room(bigint), public._in_room(bigint)
  to authenticated;


-- ── Realtime: 채팅 메시지 ─────────────────────────────────────────────
-- 그 방의 두 사람만 메시지를 읽을 수 있음 → Realtime 도 두 사람에게만 새 메시지를 알려 줌
grant select on public.chat_messages to authenticated;
drop policy if exists "채팅방 두 사람만 메시지 읽기" on public.chat_messages;
create policy "채팅방 두 사람만 메시지 읽기" on public.chat_messages
  for select to authenticated using (public._in_room(room_id));

do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
     and not exists (select 1 from pg_publication_tables
                     where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'chat_messages') then
    alter publication supabase_realtime add table public.chat_messages;
  end if;
end $$;

-- ── Realtime: 채팅방 읽음 위치 (상대가 읽으면 내 화면의 '전송됨'이 바로 '읽음'으로) ──
grant select on public.chat_rooms to authenticated;
drop policy if exists "채팅방 두 사람만 방 정보 읽기" on public.chat_rooms;
create policy "채팅방 두 사람만 방 정보 읽기" on public.chat_rooms
  for select to authenticated using ((select auth.uid()) in (owner_id, guest_id));

do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
     and not exists (select 1 from pg_publication_tables
                     where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'chat_rooms') then
    alter publication supabase_realtime add table public.chat_rooms;
  end if;
end $$;


-- ── Storage: 게시물 사진 (post-images 버킷) ───────────────────────────
-- 누구나 공개 주소로 볼 수 있고, 올리기·지우기는 로그인한 사람이 자기 폴더(<내 id>/…)에만
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('post-images', 'post-images', true, 8388608, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do update set public = true, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "post-images 본인 폴더에 올리기" on storage.objects;
create policy "post-images 본인 폴더에 올리기" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'post-images' and (storage.foldername(name))[1] = (select auth.uid()::text));

-- Storage 에서 파일을 지우려면 그 파일을 읽을(select) 권한도 있어야 함 (공개 주소로 보는 것과는 별개)
drop policy if exists "post-images 본인 사진 조회" on storage.objects;
create policy "post-images 본인 사진 조회" on storage.objects
  for select to authenticated
  using (bucket_id = 'post-images' and (storage.foldername(name))[1] = (select auth.uid()::text));

drop policy if exists "post-images 본인 사진 지우기" on storage.objects;
create policy "post-images 본인 사진 지우기" on storage.objects
  for delete to authenticated
  using (bucket_id = 'post-images' and (storage.foldername(name))[1] = (select auth.uid()::text));
