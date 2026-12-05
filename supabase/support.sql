-- 고객센터(문의 접수) — 이미 schema.sql 을 실행한 프로젝트에 이 파일만 한 번 실행 (여러 번 실행해도 안전)
-- Supabase › SQL Editor › New query 에 전체 붙여넣고 Run.
--
-- 흐름: 앱에서 문의 접수(create_inquiry) → 팀이 Supabase › Table Editor › inquiries 의 reply 칸에 답변 입력
--       → 트리거가 status='answered' 로 바꾸고 → Realtime 으로 그 사용자 앱에 바로 표시(메뉴에 빨간 점).
-- 보안: 본인 문의만 읽을 수 있음(RLS). 접수는 함수로만(내용 5~1000자, 사진은 내 폴더의 Storage 파일만,
--       1분에 1건·하루 5건 제한). 답변·상태 변경은 앱에서 불가(대시보드/서비스 키만).

create table if not exists public.inquiries (
  id          bigint generated always as identity primary key,
  user_id     uuid not null references public.profiles(id) on delete cascade,
  kind        text not null check (kind in ('bug', 'inconvenience', 'suggestion', 'report', 'other')),
  body        text not null check (length(body) between 5 and 1000),
  img         text,                                   -- 선택: 화면 캡처 (post-images 버킷, 내 폴더)
  status      text not null default 'open' check (status in ('open', 'answered', 'closed')),
  reply       text,                                   -- 팀 답변 (대시보드에서 입력)
  replied_at  timestamptz,
  seen_reply  boolean not null default false,         -- 사용자가 답변을 확인했는지 (메뉴 빨간 점)
  created_at  timestamptz not null default now()
);
create index if not exists inquiries_user_idx on public.inquiries (user_id, id desc);

alter table public.inquiries enable row level security;
revoke all on table public.inquiries from public, anon, authenticated;
-- Realtime(답변 알림)을 받으려면 select 권한과 '내 것만' 정책이 필요하다
grant select on public.inquiries to authenticated;
drop policy if exists "내 문의만 읽기" on public.inquiries;
create policy "내 문의만 읽기" on public.inquiries
  for select to authenticated using (user_id = (select auth.uid()));

-- 답변이 입력되면 상태·시각을 자동으로 맞춘다 (대시보드에서 reply 만 적어도 됨)
create or replace function public.inquiry_on_reply()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.reply is distinct from old.reply and nullif(btrim(coalesce(new.reply, '')), '') is not null then
    new.reply := left(btrim(new.reply), 2000);
    if new.status = 'open' then new.status := 'answered'; end if;
    new.replied_at := now();
    new.seen_reply := false;
  end if;
  return new;
end $$;
drop trigger if exists inquiry_on_reply on public.inquiries;
create trigger inquiry_on_reply before update on public.inquiries
  for each row execute function public.inquiry_on_reply();

create or replace function public._inquiry_json(q public.inquiries)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('id', q.id, 'kind', q.kind, 'body', q.body, 'img', q.img, 'status', q.status,
    'reply', q.reply, 'replied_at', q.replied_at, 'seen_reply', q.seen_reply, 'created_at', q.created_at);
$$;

-- 내 문의 목록 (최신순)
create or replace function public.list_inquiries()
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce((select jsonb_agg(public._inquiry_json(q) order by q.id desc)
                   from public.inquiries q where q.user_id = public._me()), '[]'::jsonb);
$$;

-- 문의 접수
create or replace function public.create_inquiry(p_kind text, p_body text, p_img text default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  me uuid := public._me();
  body text := left(btrim(coalesce(p_body, '')), 1000);
  new_id bigint;
begin
  if p_kind is null or p_kind not in ('bug', 'inconvenience', 'suggestion', 'report', 'other') then
    raise exception using errcode = 'PT400', message = '문의 유형을 골라 주세요.';
  end if;
  if length(body) < 5 then
    raise exception using errcode = 'PT400', message = '내용을 5자 이상 적어 주세요.';
  end if;
  if exists (select 1 from public.inquiries where user_id = me and created_at > now() - interval '1 minute') then
    raise exception using errcode = 'PT429', message = '문의를 너무 자주 보냈어요. 잠시 후 다시 시도해 주세요.';
  end if;
  if (select count(*) from public.inquiries where user_id = me and created_at > now() - interval '1 day') >= 5 then
    raise exception using errcode = 'PT429', message = '하루에 5건까지 접수할 수 있어요. 내일 다시 시도해 주세요.';
  end if;
  perform public._check_img(p_img, me);
  insert into public.inquiries (user_id, kind, body, img) values (me, p_kind, body, p_img) returning id into new_id;
  return (select public._inquiry_json(q) from public.inquiries q where q.id = new_id);
end $$;

-- 답변 확인 표시 (내 문의만)
create or replace function public.seen_inquiry(p_id bigint)
returns void language sql security definer set search_path = '' as $$
  update public.inquiries set seen_reply = true where id = p_id and user_id = public._me();
$$;

revoke all on function public._inquiry_json(public.inquiries), public.inquiry_on_reply() from public, anon, authenticated;
revoke all on function public.list_inquiries(), public.create_inquiry(text, text, text), public.seen_inquiry(bigint) from public;
grant execute on function public.list_inquiries(), public.create_inquiry(text, text, text), public.seen_inquiry(bigint) to authenticated;

-- Realtime: 답변(UPDATE)이 달리면 그 사용자 앱에 바로 알림
do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
     and not exists (select 1 from pg_publication_tables
                     where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'inquiries') then
    alter publication supabase_realtime add table public.inquiries;
  end if;
end $$;
