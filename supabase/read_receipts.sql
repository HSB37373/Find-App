-- 채팅 '전송됨 / 읽음' 표시 — 이미 schema.sql 을 실행한 프로젝트에 이 파일만 한 번 실행 (여러 번 실행해도 안전)
-- Supabase › SQL Editor › New query 에 전체 붙여넣고 Run.  (새 프로젝트는 schema.sql 에 이미 들어 있음)

-- 1) 샘플 글쓴이가 자동 답장하면 내 메시지를 '읽음'으로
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

-- 2) 상대가 어디까지 읽었는지 알려 주는 함수 (로그인한 사람만)
-- 상대가 마지막으로 읽은 메시지 id → 내 메시지의 '전송됨 / 읽음' 표시
create or replace function public.room_read(p_room bigint)
returns bigint language plpgsql stable security definer set search_path = '' as $$
declare
  me uuid := public._me();
  r public.chat_rooms := public._my_room(p_room, me);
begin
  return case when r.owner_id = me then r.guest_read else r.owner_read end;
end $$;
revoke all on function public.room_read(bigint) from public, anon;
grant execute on function public.room_read(bigint) to authenticated;

-- 3) 상대가 읽는 순간 바로 반영되도록 Realtime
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
