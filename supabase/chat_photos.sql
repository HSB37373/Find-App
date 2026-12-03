-- 채팅 사진 보내기 (카메라·갤러리) — 이미 schema.sql 을 실행한 프로젝트에 이 파일만 한 번 실행 (여러 번 실행해도 안전)
-- Supabase › SQL Editor › New query 에 전체 붙여넣고 Run.  (새 프로젝트는 schema.sql 에 이미 들어 있음)
-- 사진 파일은 게시물 사진과 같은 post-images 버킷의 <내 id>/ 폴더에 올라간다 (기존 업로드 정책 그대로 사용)

alter table public.chat_messages add column if not exists img text;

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

revoke all on function public.send_image(bigint, text) from public, anon;
grant execute on function public.send_image(bigint, text) to authenticated;
