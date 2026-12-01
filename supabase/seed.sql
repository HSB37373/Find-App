-- ══════════════════════════════════════════════════════════════════════
-- 찾았대 — Supabase 샘플 데이터 (samples.json 에서 만든 파일. samples.json 을 바꾸면 이 파일도 다시 만들어야 함)
-- schema.sql 을 실행한 뒤 SQL Editor 에서 한 번 실행하세요. 이미 넣었으면 아무것도 하지 않습니다.
-- 샘플 글쓴이는 로그인할 수 없는 계정이고, 이들에게 채팅하면 정해 둔 답이 자동으로 옵니다.
-- ══════════════════════════════════════════════════════════════════════
do $$
begin
  if exists (select 1 from public.profiles where is_sample) then
    raise notice '샘플 데이터가 이미 있습니다';
    return;
  end if;

  insert into public.profiles (id, student_id, nickname, is_sample) values
    ('5a3b1e00-0000-4000-8000-000000000001', 'sample:kim_sw', 'kim_sw', true),
    ('5a3b1e00-0000-4000-8000-000000000002', 'sample:inchang_helper', 'inchang_helper', true),
    ('5a3b1e00-0000-4000-8000-000000000003', 'sample:park_2023', 'park_2023', true),
    ('5a3b1e00-0000-4000-8000-000000000004', 'sample:lee_campus', 'lee_campus', true),
    ('5a3b1e00-0000-4000-8000-000000000005', 'sample:choi_yun', 'choi_yun', true),
    ('5a3b1e00-0000-4000-8000-000000000006', 'sample:shin_helper', 'shin_helper', true),
    ('5a3b1e00-0000-4000-8000-000000000007', 'sample:jung_h', 'jung_h', true);

  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000001', 'lost', '검정 에어팟 케이스 분실', '전자기기', '중앙도서관 3층 열람실', '2026-06-10', '자리 옮기다 잃어버렸어요. 흰색 스티커가 붙은 검정 에어팟 케이스입니다.', 'active', null, 47, 'images/airpods-case.jpg', null);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000002', 'found', '바나나 인형 키링 습득', '기타', '공학관 엘리베이터 앞', '2026-05-11', '공학관 1층 엘리베이터 앞에서 발견했습니다. 노란 얼굴에 하얀 눈썹이 특징입니다.', 'active', null, 310, 'images/banana-keyring.jpg', '{"lat": 37.2112, "lng": 126.9742, "addr": "수원대학교 공학관", "detail": "1층 엘리베이터 앞"}'::jsonb);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000003', 'lost', '학생증 분실 (홍길동)', '카드/신분증', '학생식당 1층', '2026-06-08', '점심 먹고 학생증이 없어졌어요. 발견하시면 연락 주세요.', 'active', null, 22, 'images/student-id.jpg', null);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000004', 'found', '검정 우산 습득', '기타', '본관 1층 우산꽂이 옆', '2026-06-12', '본관 1층 입구 검정 우산. 손잡이에 노란 고무줄이 묶여 있어요.', 'active', null, 88, 'images/umbrella.jpg', '{"lat": 37.2098, "lng": 126.977, "addr": "수원대학교 본관", "detail": "1층 우산꽂이 옆"}'::jsonb);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000005', 'lost', '파란색 나이키 후드 분실', '의류', '체육관 라커룸', '2026-06-05', '파란색 나이키 후드 왼쪽 소매 안쪽에 볼펜 자국 있어요.', 'resolved', '5a3b1e00-0000-4000-8000-000000000006', 15, 'images/blue-hoodie.jpg', null);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000006', 'found', '갤럭시 버즈', '전자기기', '소프트웨어관 302호', '2026-06-13', '의자 아래에서 갤럭시 이어버즈 베이지색 케이스를 발견했습니다.', 'active', null, 134, 'images/galaxy-buds.jpg', '{"lat": 37.2086, "lng": 126.9778, "addr": "수원대학교 소프트웨어관", "detail": "302호"}'::jsonb);
  insert into public.posts (author_id, type, title, category, location, date, description, status, resolved_with, views, img, coords) values
    ('5a3b1e00-0000-4000-8000-000000000007', 'lost', '연두색 텀블러 분실', '기타', '글경708호', '2026-06-14', '테이블에 연두색 텀블러를 두고 왔습니다. 안쪽에 흠집이 있어요.', 'active', null, 31, 'images/tumbler.jpg', null);

  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values ((select id from public.posts where title = '파란색 나이키 후드 분실'), '5a3b1e00-0000-4000-8000-000000000005', '5a3b1e00-0000-4000-8000-000000000006', array['답장이 빨라요','물건을 깨끗하게 보관해줬어요','친절하고 매너가 좋아요']::text[], '{}'::text[], '라커룸에 두고 간 후드 찾아주셔서 정말 감사해요!', true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000001', '5a3b1e00-0000-4000-8000-000000000002', array['답장이 빨라요','약속 시간을 잘 지켜요','친절하고 매너가 좋아요']::text[], '{}'::text[], '도서관 앞에서 바로 건네주셨어요 👍', true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000003', '5a3b1e00-0000-4000-8000-000000000002', array['약속 시간을 잘 지켜요','물건을 깨끗하게 보관해줬어요']::text[], '{}'::text[], null, true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000004', '5a3b1e00-0000-4000-8000-000000000002', array['답장이 빨라요','약속 시간을 잘 지켜요','물건을 깨끗하게 보관해줬어요','위치를 정확히 알려줬어요']::text[], '{}'::text[], '공학관 키링 주인이에요. 감사합니다!', true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000007', '5a3b1e00-0000-4000-8000-000000000002', array['친절하고 매너가 좋아요','답장이 빨라요']::text[], '{}'::text[], null, true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000001', '5a3b1e00-0000-4000-8000-000000000006', array['위치를 정확히 알려줬어요','답장이 빨라요']::text[], '{}'::text[], null, true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000003', '5a3b1e00-0000-4000-8000-000000000006', array['친절하고 매너가 좋아요','약속 시간을 잘 지켜요']::text[], '{}'::text[], '학생증 찾아주셔서 감사해요 🙏', true);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000002', '5a3b1e00-0000-4000-8000-000000000004', array['답장이 빨라요','친절하고 매너가 좋아요']::text[], '{}'::text[], null, false);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000002', '5a3b1e00-0000-4000-8000-000000000001', array['약속 시간을 잘 지켜요']::text[], '{}'::text[], null, false);
  insert into public.reviews (post_id, from_id, to_id, good_tags, bad_tags, comment, returned) values (null, '5a3b1e00-0000-4000-8000-000000000006', '5a3b1e00-0000-4000-8000-000000000007', '{}'::text[], array['약속을 지키지 않았어요']::text[], null, false);

  insert into public.sample_replies (post_title, seq, body) values
    ('바나나 인형 키링 습득', 1, '안녕하세요 현재 제가 보관하고 있습니다. 직접 드릴까요 아니면 학생회관에 있는 학생회관 분실물 센터에 맡겨놓을까요?'),
    ('바나나 인형 키링 습득', 2, '네 알겠습니다. 제가 일정이 있어서 오후3시 이후에 맡겨놓도록 하겠습니다'),
    ('*', 1, '확인했습니다! 연락처 알려드릴게요 😊'),
    ('*', 2, '네, 맞아요! 언제 오실 수 있나요?'),
    ('*', 3, '학생처에 맡겨뒀어요. 주중 방문해 주세요!'),
    ('*', 4, '아, 정말요? 감사합니다! 🙏'),
    ('*', 5, '잠깐만요, 지금 확인 중이에요 👀')
  on conflict do nothing;
end $$;
