import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import config, db, news, qa, stories, write  # noqa: E402

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>배우 A, 촬영 중 부상 - 가신문</title><link>https://news.google.com/x1</link>
<pubDate>Mon, 16 Nov 2026 07:05:15 GMT</pubDate><source>가신문</source>
<description>&lt;ol&gt;&lt;li&gt;&lt;a href="https://n/1"&gt;배우 A, 촬영 중 부상&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;가신문&lt;/font&gt;&lt;/li&gt;&lt;li&gt;&lt;a href="https://n/2"&gt;A 소속사 "회복 중"&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;나일보&lt;/font&gt;&lt;/li&gt;&lt;/ol&gt;</description></item>
</channel></rss>"""


class T(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load_config()
        self.conn = db.connect(":memory:")

    def test_parse_rss(self):
        items = news.parse(RSS.encode(), "entertainment")
        self.assertEqual(items[0]["title"], "배우 A, 촬영 중 부상")
        self.assertEqual(items[0]["heat"], 2)
        self.assertEqual(items[0]["related"][0]["outlet"], "나일보")

    def test_fake_story_passes_rules(self):
        story = write.FakeWriter().write({}, "", "연예")
        self.assertEqual(qa.check(story, self.cfg), [])

    def test_rules_catch_problems(self):
        story = write.FakeWriter().write({}, "", "연예")
        story["sources"] = story["sources"][:1]
        story["body_md"] += "\n\n그는 폭행을 저질렀다."
        story["title"] = "사기꾼 " + story["title"]
        probs = " ".join(qa.check(story, self.cfg))
        self.assertIn("출처 부족", probs)
        self.assertIn("단정", probs)
        self.assertIn("사기꾼", probs)

    def test_hedged_allegation_ok(self):
        story = write.FakeWriter().write({}, "", "연예")
        story["body_md"] += "\n\n가신문은 그가 폭행을 저질렀다는 의혹을 보도했다."
        self.assertEqual(qa.check(story, self.cfg), [])

    def test_quote_pairs(self):
        story = write.FakeWriter().write({}, "", "연예")
        story["body_md"] += '\n\n그는 "괜찮다"고 했습니다. ' + "가" * 80 + ' 소속사는 "회복 중"이라고 밝혔습니다.'
        self.assertEqual(qa.check(story, self.cfg), [])
        story["body_md"] += '\n\n"' + "나" * 80 + '"'
        self.assertTrue(any("인용" in x for x in qa.check(story, self.cfg)))

    def test_media_rules(self):
        from pipeline import media
        self.assertIsNotNone(media.license_rank("CC BY 3.0"))
        self.assertIsNotNone(media.license_rank("CC BY-SA 4.0"))
        self.assertIsNotNone(media.license_rank("CC0"))
        self.assertIsNone(media.license_rank("CC BY-NC 4.0"))
        self.assertIsNone(media.license_rank("CC BY-ND 2.0"))
        self.assertIsNone(media.license_rank("Fair use"))
        self.assertTrue(media.name_in_title("File:20250310 Cha Eunwoo 차은우 01.jpg", ["Cha Eun-woo", "차은우"]))
        self.assertFalse(media.name_in_title("File:Seoul street.jpg", ["Cha Eun-woo", "차은우"]))

    def test_plan_visuals_places_schema(self):
        """장소 사진을 켜면 장면 계획 스키마에 place 칸이 붙는다 (12-23 pilot에서 copy 미import로 실패)."""
        from pipeline import write
        w = write.ClaudeWriter.__new__(write.ClaudeWriter)
        seen = {}
        w._call = lambda system, user, schema, effort, **kw: seen.setdefault("schema", schema) and {}
        w.plan_visuals({"title": "t"}, has_people=False, places=True)
        item = seen["schema"]["properties"]["scenes"]["items"]
        self.assertIn("place", item["required"])
        self.assertNotIn("place", write.VISUAL_SCHEMA["properties"]["scenes"]["items"]["required"])

    def test_places_choose(self):
        """실제 장소 사진: 나라가 맞고 이름이 같은 항목만, 동명이지는 쓰지 않는다 (12-13)."""
        from pipeline import media, places
        val = lambda v: [{"mainsnak": {"datavalue": {"value": v}}}]
        def ent(i, name, country=None, pos=None):
            c = {"P18": val(f"{i}.jpg")}
            if country:
                c["P17"] = val({"id": country})
            if pos:
                c["P625"] = val({"latitude": pos[0], "longitude": pos[1]})
            return {"id": i, "labels": {"ko": {"value": name}}, "claims": c}
        general = ent("Q1", "헌법재판소")                                  # 나라 없는 일반 개념
        korea = ent("Q2", "대한민국 헌법재판소", "Q884", (37.58, 126.98))
        japan = ent("Q3", "국회의사당", "Q17", (35.67, 139.74))
        self.assertEqual(places.choose("헌법재판소", [general, korea])["id"], "Q2")
        self.assertIsNone(places.choose("헌법재판소", [general]))
        self.assertIsNone(places.choose("국회의사당", [japan]))
        self.assertEqual(places.choose("국회의사당", [japan], abroad=True)["id"], "Q3")
        self.assertIsNone(places.choose("헌법", [korea]))                  # 이름 일부만 같으면 안 됨
        a, b = ent("Q4", "중앙시장", "Q884", (37.5, 127.0)), ent("Q5", "중앙시장", "Q884", (35.1, 129.0))
        self.assertIsNone(places.choose("중앙시장", [a, b]))
        self.assertTrue(places.license_ok("KOGL Type 1"))
        self.assertFalse(places.license_ok("KOGL Type 3"))
        self.assertIsNone(media.license_rank("KOGL Type 1"))               # 인물 사진에는 아직 쓰지 않는다

    def test_visuals_place_photo(self):
        """place 사진은 켰을 때만 쓰고, 화면에 장소 이름을 적는다."""
        from unittest import mock
        from pipeline import media, places, visuals
        item = {"title": "File:a.jpg", "license": "CC0", "artist": "x", "thumb": "u", "page": "p", "source": "s"}
        plan = {"abroad": False, "scenes": [{"scene": "what", "kind": "photo", "who": "", "query_en": "q",
                                             "place": "한라산", "emoji": "", "big": "", "sub": "", "items": []}]}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(places, "candidates", return_value=[item]) as cand, \
                mock.patch.object(visuals, "topic_candidates", return_value=[dict(item, title="File:b.jpg")]), \
                mock.patch.object(media, "_download", return_value=True):
            off = visuals.resolve(plan, [], Path(d))
            cand.assert_not_called()
            on = visuals.resolve(plan, [], Path(d), use_places=True)
        self.assertEqual([s["label"] for s in off[0]["shots"]], ["자료 사진"])
        self.assertEqual([s["label"] for s in on[0]["shots"]], ["한라산 · 자료 사진", "자료 사진"])

    def test_open_with_person(self):
        """첫 대본이 말하는 인물로만 시작하고, 사진이 없으면 원래 계획으로 돌아간다 (12-25)."""
        from unittest import mock
        from pipeline import media, visuals
        def plan():
            return {"abroad": False, "scenes": [{"scene": "hook", "kind": "number", "who": "", "query_en": "", "emoji": "",
                                                 "big": "3", "sub": "", "items": []}]}
        def sh(text):
            return {"scenes": {"hook": {"narration": text}},
                    "people": [{"name_ko": "김광규", "name_en": "", "aliases": []},
                               {"name_ko": "이서진", "name_en": "", "aliases": []},
                               {"name_ko": "진", "name_en": "", "aliases": []}]}
        p = plan()
        self.assertTrue(visuals.open_with_person(p, sh("이서진과 김광규가 늦었습니다")))
        self.assertEqual((p["scenes"][0]["kind"], p["scenes"][0]["who"]), ("person", "이서진"))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(media, "gather", return_value=[]):
            out = visuals.resolve(p, sh("")["people"], Path(d))
        self.assertEqual(out[0]["kind"], "number")
        q = plan()
        self.assertFalse(visuals.open_with_person(q, sh("사진 한 장이 화제입니다")))
        self.assertEqual(q["scenes"][0]["kind"], "number")

    def test_hook_alt_queries(self):
        """첫 화면 검색 결과가 0장이면 예비 검색어로 찾고, 검수에는 그 검색어를 넘긴다 (12-25 pilot)."""
        from unittest import mock
        from pipeline import media, visuals
        item = {"title": "File:a.jpg", "license": "CC0", "artist": "x", "thumb": "u", "page": "p", "source": "s"}
        sc = {"kind": "photo", "who": "", "query_en": "too long query", "emoji": "", "big": "", "sub": "", "items": []}
        plan = {"abroad": False, "hook_alt_en": ["insulin pen"],
                "scenes": [dict(sc, scene="hook"), dict(sc, scene="what")]}
        wants = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(visuals, "topic_candidates", side_effect=lambda q: [item] if q == "insulin pen" else []), \
                mock.patch.object(media, "_download", return_value=True):
            out = visuals.resolve(plan, [], Path(d), vet_topic=lambda p, w: wants.extend(w) or {0})
        self.assertEqual([s["kind"] for s in out], ["photo", "emoji"])
        self.assertEqual(wants, ["insulin pen"])

    def test_media_date_text(self):
        """글자로 적힌 촬영일이 있어도 사진 검색·정렬이 멈추지 않는다 (12-13)."""
        from unittest import mock
        from pipeline import media
        self.assertEqual(media._date("2019-10-25 11:00"), "2019-10-25")
        self.assertEqual(media._date("2019년 10월"), "2019")
        self.assertEqual(media._date("circa 1910"), "")
        pages = {str(i): {"title": f"File:김병만 {i}.jpg", "imageinfo": [{
            "width": 900, "height": 1200, "url": "u", "extmetadata": {
                "LicenseShortName": {"value": "CC BY 4.0"}, "DateTimeOriginal": {"value": d}}}]}
            for i, d in enumerate(["촬영일 모름", "2012-06-20", "2024-01-02"])}
        resp = mock.Mock(json=lambda: {"query": {"pages": pages}})
        with mock.patch.object(media.requests, "get", return_value=resp):
            out = media.search(["김병만"])
        self.assertEqual([x["date"] for x in out], ["2024-01-02", "2012-06-20", ""])

    def test_assign_media(self):
        from pipeline import media, shorts
        ph = [media.Media("photo", Path(f"p{i}"), f"t{i}", "", "CC BY 3.0", "", "") for i in range(2)]
        cl = media.Media("clip", Path("c"), "c", "", "CC BY 3.0", "", "")
        self.assertEqual(shorts.assign_media([]), [None] * 5)
        out = shorts.assign_media(ph + [cl])
        self.assertEqual(out[0].kind, "photo")
        self.assertEqual(out[1].kind, "clip")
        self.assertTrue(all(m.kind == "photo" for m in out[2:]))

    def test_band_rules(self):
        story = write.FakeWriter().write({}, "", "연예")
        story["shorts"]["band"] = {"text": "아주 긴 고정 제목이 열여덟 자를 훌쩍 넘어감", "hot": "없는말"}
        probs = " ".join(qa.check(story, self.cfg))
        self.assertIn("band", probs)

    def test_instagram_caption(self):
        from pipeline import instagram
        cap = instagram.caption_for({"title": "제목 #Shorts", "tags": '["연예"]'}, "https://x/p/")
        self.assertTrue(cap.startswith("제목\n"))
        self.assertIn("#연예", cap)

    def test_end_to_end_fake(self):
        news.store(self.conn, news.parse(RSS.encode(), "entertainment"))
        self.conn.execute("UPDATE candidates SET published_at = ?", (db.now_iso(),))
        summary = {}
        stories.run(self.conn, self.cfg, write.FakeWriter(), summary)
        self.assertEqual(len(summary["published"]), 1)
        summary = {}
        stories.run(self.conn, self.cfg, write.FakeWriter(), summary)   # 같은 후보는 다시 쓰지 않음
        self.assertEqual(summary["published"], [])

    def test_review_rejection_not_published(self):
        news.store(self.conn, news.parse(RSS.encode(), "entertainment"))
        self.conn.execute("UPDATE candidates SET published_at = ?", (db.now_iso(),))
        summary = {}
        stories.run(self.conn, self.cfg, write.FakeWriter(approve=False), summary)
        self.assertEqual(summary["published"], [])
        self.assertEqual(len(summary["rejected"]), 1)

    def test_site_build_and_withdraw(self):
        from pipeline import run, site
        news.store(self.conn, news.parse(RSS.encode(), "entertainment"))
        self.conn.execute("UPDATE candidates SET published_at = ?", (db.now_iso(),))
        summary = {}
        stories.run(self.conn, self.cfg, write.FakeWriter(), summary)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "public"
            self.assertEqual(site.build(self.conn, self.cfg, out), 1)
            page = (out / "posts" / summary["published"][0]["slug"] / "index.html").read_text(encoding="utf-8")
            self.assertIn("출처", page)
            self.assertIn("나일보", page)
            run.withdraw(self.conn, summary["published"][0]["slug"])
            self.assertEqual(site.build(self.conn, self.cfg, out), 0)


    def test_shorts_motion_falls_back_to_cards(self):
        """새 방식이 실패해도 기존 카드 방식으로 영상이 만들어진다."""
        from unittest import mock
        from pipeline import shorts
        news.store(self.conn, news.parse(RSS.encode(), "entertainment"))
        self.conn.execute("UPDATE candidates SET published_at = ?", (db.now_iso(),))
        stories.run(self.conn, self.cfg, write.FakeWriter(), {})
        story = shorts.plan(self.conn, self.cfg)[0]
        self.cfg["shorts"].update(renderer="motion", tts_provider="silent", media=False)
        with tempfile.TemporaryDirectory() as d,                 mock.patch.object(shorts, "_motion", side_effect=RuntimeError("no node")):
            ok, probs = shorts.produce(self.conn, self.cfg, story, Path(d), writer=write.FakeWriter())
            self.assertTrue(ok, probs)
            self.assertTrue((Path(d) / f"{story['slug']}.mp4").exists())
        v = json.loads(self.conn.execute("SELECT variant FROM videos").fetchone()[0])
        self.assertEqual(v["layout"], "frame")

    def test_learning_loop(self):
        """성과 → 상대 점수 → 테마 가중치(0.5~2.0, 표본 3개 미만은 1.0) → 지침."""
        from unittest import mock
        from pipeline import learn, metrics
        metrics.ensure(self.conn)
        old = "2026-01-01T00:00:00+00:00"
        cats = ["연예"] * 4 + ["꿀팁"] * 4
        for i, cat in enumerate(cats):
            slug = f"s{i}"
            theme = "neon" if i < 4 else "mint"
            self.conn.execute("INSERT INTO videos (slug, title, description, tags, seconds, status, youtube_id, variant, created_at, updated_at) "
                              "VALUES (?, ?, '', '[]', 50, 'uploaded', ?, ?, ?, ?)",
                              (slug, f"제목{i}", f"yt{i}", json.dumps({"theme": theme, "layout": "motion", "photos": i % 2}), old, old))
            metrics.save(self.conn, slug, "youtube", views=1000 if i >= 4 else 100, retention=80)
        # 분야·화면 구성은 _features 를 흉내 낸다 (stories 표는 컬럼이 많아 직접 넣지 않음)
        feats = {f"s{i}": {"title": f"제목{i}", "category": c, "theme": "neon" if i < 4 else "mint",
                           "layout": "motion", "visual": "photo" if i % 2 else "nophoto"} for i, c in enumerate(cats)}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(learn, "PLAYBOOK", Path(d) / "pb.json"), \
                mock.patch.object(learn, "_features", return_value=feats):
            res = learn.update(self.conn, writer=None)
            self.assertEqual(res["scored"], 8)
            w = res["theme_weights"]
            self.assertGreater(w["mint"], 1.0)
            self.assertLess(w["neon"], 1.0)
            self.assertTrue(all(learn.W_MIN <= x <= learn.W_MAX for x in w.values()))
            self.assertEqual(w["paper"], 1.0)          # 표본 없음 → 계속 시험
            g = learn.guidance(learn.load(), "pick")
            self.assertIn("꿀팁", g)
            self.assertIn("항상 우선", g)
            self.assertEqual(learn.guidance(learn.load(), "write"), "")   # 교훈이 아직 없음

    def test_engaged_views_column_added(self):
        """옛 metrics 표에 유효 조회 칸을 더하고, 유효 조회가 실패해도 다른 지표는 저장된다."""
        from unittest import mock
        from pipeline import metrics, youtube
        self.conn.executescript("DROP TABLE IF EXISTS metrics; CREATE TABLE metrics (slug TEXT NOT NULL, "
                                "platform TEXT NOT NULL, day TEXT NOT NULL, views INTEGER, likes INTEGER, comments INTEGER, "
                                "retention REAL, shares INTEGER, PRIMARY KEY (slug, platform, day));")
        self.conn.execute("INSERT INTO videos (slug, title, description, tags, seconds, status, youtube_id, created_at, updated_at) "
                          "VALUES ('e1', 't', '', '[]', 40, 'uploaded', 'vid1', '2026-01-01', '2026-01-01')")
        resp = mock.Mock()
        resp.json.return_value = {"items": [{"id": "vid1", "statistics": {"viewCount": "100"}}]}
        for eng, want in ((mock.Mock(return_value={"vid1": 60}), 60), (mock.Mock(side_effect=RuntimeError("x")), None)):
            with mock.patch.object(youtube, "configured", return_value=True), \
                    mock.patch.object(youtube, "access_token", return_value="t"), \
                    mock.patch.object(youtube, "analytics", return_value={"vid1": {"avg_view_pct": 50.0}}), \
                    mock.patch.object(youtube, "engaged_views", eng), \
                    mock.patch.object(metrics.requests, "get", return_value=resp):
                metrics.collect_youtube(self.conn)
            row = self.conn.execute("SELECT views, retention, engaged FROM metrics WHERE slug = 'e1'").fetchone()
            self.assertEqual(tuple(row), (100, 50.0, want))

    def test_pick_layout_follows_weights(self):
        from pipeline import shorts
        slugs = [f"20261125-{i:04x}" for i in range(400)]
        even = sum(shorts.pick_layout(x) == "motion" for x in slugs) / 400
        skew = sum(shorts.pick_layout(x, {"motion": 0.5, "frame": 1.5}) == "motion" for x in slugs) / 400
        self.assertTrue(0.4 < even < 0.6, even)
        self.assertTrue(0.15 < skew < 0.35, skew)
        self.assertEqual(shorts.pick_layout(slugs[0]), shorts.pick_layout(slugs[0]))

    def test_person_photo_matches_scene(self):
        """장면 대본의 인물(who) 사진만 넣는다. 그 인물 사진이 없으면 다른 출연자 사진 대신 이모지."""
        from unittest import mock
        from pipeline import media, visuals
        people = [{"name_ko": "김종국", "name_en": "Kim Jong-kook", "aliases": []},
                  {"name_ko": "안재현", "name_en": "Ahn Jae-hyun", "aliases": []}]
        self.assertIs(visuals.match_person("Kim Jong-kook", people), people[0])
        self.assertIsNone(visuals.match_person("", people))
        self.assertIs(visuals.match_person("", people[:1]), people[0])
        only_ahn = [media.Media("photo", Path("a.jpg"), "File:Ahn.png", "HB", "CC BY 3.0", "", "안재현")]
        plan = {"scenes": [{"scene": "hook", "kind": "person", "who": "김종국", "emoji": ""},
                           {"scene": "reaction", "kind": "person", "who": "안재현", "emoji": ""}]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(media, "gather", return_value=only_ahn):
            out = visuals.resolve(plan, people, Path(d))
        self.assertEqual(out[0]["kind"], "emoji")
        self.assertEqual(out[1]["kind"], "person")
        self.assertEqual(out[1]["title"], "File:Ahn.png")


    def test_channel_audit_flags_unknown_videos(self):
        from pipeline import run
        self.conn.execute("INSERT INTO videos (slug, title, description, tags, seconds, status, youtube_id, variant, created_at, updated_at) "
                          "VALUES ('s1', 't', '', '[]', 50, 'uploaded', 'OURS', '{}', 'x', 'x')")
        res = run.channel_audit(self.conn, {"channel": "이슈 한입", "videos": [
            {"id": "OURS", "title": "우리 영상", "privacy": "public"},
            {"id": "OTHER", "title": "맞춤법 퀴즈", "privacy": "private"}]})
        self.assertEqual(res["total"], 2)
        self.assertEqual([v["id"] for v in res["unknown"]], ["OTHER"])
        self.assertEqual(res["missing"], [])

    def test_channel_audit_rechecks_missing_and_dedupes(self):
        from unittest import mock
        from pipeline import run, youtube
        for vid in ("A", "B", "C"):
            self.conn.execute("INSERT INTO videos (slug, title, description, tags, seconds, status, youtube_id, variant, created_at, updated_at) "
                              f"VALUES ('s{vid}', 't', '', '[]', 50, 'uploaded', '{vid}', '{{}}', 'x', 'x')")
        listing = {"channel": "이슈 한입", "videos": [{"id": "A", "privacy": "public"}, {"id": "A", "privacy": "public"}]}
        with mock.patch.object(youtube, "configured", return_value=True),                 mock.patch.object(youtube, "channel_uploads", return_value=listing),                 mock.patch.object(youtube, "videos_privacy", return_value={"B": "public"}) as vp:
            res = run.channel_audit(self.conn)
        vp.assert_called_once_with(["B", "C"])
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["missing"], ["C"])
        self.assertEqual(res["rechecked"], ["B"])
        self.assertEqual(res["unknown"], [])

    def test_caption_keeps_number_with_counter(self):
        from pipeline import motion
        ch = motion.caption_chunks(None, "식약처가 배달음식점과 무인카페 5천7백여 곳을 점검해 91곳을 적발했는데, 한정선도 포함됐어요.", 10.0)
        texts = [" ".join(w for _t, w in c["words"]) for c in ch]
        self.assertFalse(any(t.startswith("곳을") for t in texts), texts)
        self.assertTrue(any("5천7백여 곳을" in t for t in texts), texts)

    def test_emoji_similar_folders(self):
        from pipeline import visuals
        folders = ["1st place medal", "2nd place medal", "Balance scale", "Satellite antenna", "Person bowing"]
        self.assertEqual(visuals.similar_folders("SCALES", folders), ["Balance scale"])
        self.assertEqual(visuals.similar_folders("PERSON BOWING DEEPLY", folders), ["Person bowing"])
        self.assertEqual(visuals.similar_folders("LOVE LETTER", folders), [])  # 겹치는 단어 없으면 메달로 바뀌지 않음
        faces = ["Angry face", "Smiling face with horns", "Grinning face with big eyes", "Star-struck"]
        self.assertNotIn("Smiling face with horns", visuals.similar_folders("SMILING FACE WITH HEART-SHAPED EYES", faces))
        self.assertEqual(visuals.similar_folders("SMILING FACE WITH HORNS", faces)[0], "Smiling face with horns")
        self.assertEqual(visuals.similar_folders("GRINNING FACE", faces), ["Grinning face with big eyes"])  # 'face'만 겹치는 폴더는 제외
        # 12-03: 전체 목록에 'Sake'가 있으면 🍶(SAKE BOTTLE AND CUP)가 'Baby bottle'보다 먼저
        self.assertEqual(visuals.similar_folders("SAKE BOTTLE AND CUP", ["Baby bottle", "Lotion bottle", "Sake"])[0], "Sake")

    def test_fluent_folders_full_tree(self):
        """contents API(1000개 상한) 대신 git tree API로 폴더 전체를 받는다."""
        from unittest import mock
        from pipeline import visuals

        class R:
            def __init__(self, data):
                self.status_code, self._d = 200, data

            def json(self):
                return self._d

        def fake_get(url, **_kw):
            if url.endswith("/git/trees/main"):
                return R({"tree": [{"path": "assets", "sha": "abc", "type": "tree"}]})
            if url.endswith("/git/trees/abc"):
                return R({"tree": [{"path": f"F{i}", "type": "tree"} for i in range(1500)] + [{"path": "x.md", "type": "blob"}]})
            raise AssertionError(url)
        old = visuals._FOLDERS
        try:
            visuals._FOLDERS = None
            with mock.patch.object(visuals.requests, "get", side_effect=fake_get):
                self.assertEqual(len(visuals._fluent_folders()), 1500)
        finally:
            visuals._FOLDERS = old

    def test_publish_slot(self):
        from datetime import datetime, timezone
        from pipeline.run import publish_slot
        now = datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc)  # KST 12-03 03:30
        slots = ["07:30", "12:00", "19:00"]
        self.assertEqual(publish_slot(slots, 0, now), "2026-12-02T22:30:00Z")  # KST 07:30 같은 날
        self.assertEqual(publish_slot(slots, 1, now), "2026-12-03T03:00:00Z")
        self.assertEqual(publish_slot(slots, 2, now), "2026-12-03T10:00:00Z")
        self.assertEqual(publish_slot(slots, 3, now), "2026-12-02T22:30:00Z")  # 넘치면 처음으로
        late = datetime(2026, 12, 2, 22, 20, tzinfo=timezone.utc)  # KST 07:20: 20분 안이면 다음 날
        self.assertEqual(publish_slot(slots, 0, late), "2026-12-03T22:30:00Z")
        self.assertIsNone(publish_slot([], 0, now))

    def test_namesake_conflict(self):
        from pipeline.media import namesake_conflict
        names = ["Kim Young-chul", "김영철", "Kim Young-chul (comedian)", "Kim Yeong-cheol"]
        self.assertTrue(namesake_conflict(["Category:Kim Young-chul (actor) in 2013", "Category:Iris 2"], names))
        self.assertFalse(namesake_conflict(["Category:Kim Young-chul (comedian)"], names))
        self.assertFalse(namesake_conflict(["Category:Kim Young-chul"], names))
        self.assertFalse(namesake_conflict(["Category:Iris 2 press conference"], names))
        self.assertTrue(namesake_conflict(["Category:Kim Young-chul (actor)"], ["Kim Young-chul", "김영철"]))

    def test_other_person_only(self):
        from pipeline.media import other_person_only
        names = ["Lalisa Manobal", "리사", "Lisa (rapper)", "Lisa Manobal", "Lisa of BLACKPINK"]
        self.assertTrue(other_person_only(["Category:Jennie Kim in 2019", "Category:Images from YouTube"], names))
        self.assertTrue(other_person_only(["Category:Rosé Park in 2019", "Category:Golden Disc Awards 2019"], names))
        self.assertFalse(other_person_only(["Category:Lalisa Manobal in 2019", "Category:Jennie Kim in 2019"], names))
        self.assertFalse(other_person_only(["Category:Lisa (rapper) in 2023"], names))
        self.assertFalse(other_person_only(["Category:Golden Disc Awards 2019"], names))
        both = "File:190105 블랙핑크(BLACKPINK) 제니&리사 포커스 33회 골든디스크 시상식 레드카펫 4K영상 (1).png"
        self.assertTrue(other_person_only(["Category:Jennie Kim in 2019"], names, both))
        # 한 사람 파일은 분류 표기가 달라도 그대로 (Jen-Hsun Huang ↔ Jensen Huang)
        self.assertFalse(other_person_only(["Category:Jen-Hsun Huang in 2026"], ["Jensen Huang", "젠슨 황"],
                                           "File:Jensen huang stanford 2026-04-30 009.jpg"))

    def test_name_in_title_word_boundary(self):
        from pipeline.media import name_in_title
        self.assertFalse(name_in_title("File:07052026 Kim Min-seok 2.jpg", ["Kim Min", "김민"]))
        self.assertFalse(name_in_title("File:김민석 2024.jpg", ["김민"]))
        self.assertTrue(name_in_title("File:07052026 Kim Min-seok 2.jpg", ["Kim Min-seok"]))
        self.assertTrue(name_in_title("File:Kim Min at event 2019.jpg", ["Kim Min"]))
        self.assertTrue(name_in_title("File:Robert Pattinson 2019.jpg", ["Robert Pattinson"]))
        self.assertTrue(name_in_title("File:배우_김민_2020.jpg", ["김민"]))
        self.assertTrue(name_in_title("Category:Kim Min-seok (actor)", ["Kim Minseok"]))

    def test_motion_layout_two_line_band_and_shots(self):
        """12-03 벤치마킹: 두 줄 제목, 사진 장면은 2장 번갈아, 상자 자막, 장면 헤드라인 상자 없음."""
        from pipeline import cards, motion
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            img, mp3 = d / "a.jpg", d / "a.mp3"
            img.write_bytes(b"x"); mp3.write_bytes(b"x")
            shot = {"file": img, "credit": "A · CC BY 4.0", "label": "자료 사진", "title": "t", "page": ""}
            scenes = [{"kind": "photo", **shot, "shots": [shot, dict(shot)]}] + [{"kind": "emoji", "emoji": "✨"}] * 4
            parts = [{"audio": mp3, "secs": 6.0, "words": None, "headline": "h", "narration": "치료제도 백신도 없는 병이 번지고 있습니다."}] * 5
            sh = {"band": {"text": "\"치료제·백신도 없어\"", "line2": "무섭게 늘어나는 무덤", "hot": ""}}
            motion.build(d / "p", {"category": "사회"}, sh, scenes, parts, cards.THEMES[next(iter(cards.THEMES))], "이슈 한입")
            html = (d / "p" / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="l1"', html)
        self.assertIn("무섭게 늘어나는 무덤", html)
        self.assertIn('id="s0p1"', html)          # 두 번째 사진
        self.assertNotIn('class="clip head"', html)
        self.assertLessEqual(motion.band_size("무섭게 늘어나는 무덤") * 10, 980)

    def test_world_feed_without_world_category(self):
        """12-03 사용자: '해외' 분야가 아니라 한국 시청자가 흥미 있을 소재가 기준. 세계 뉴스는 후보 출처로만."""
        self.assertNotIn("해외", write.CATEGORIES)
        self.assertIn("멈춰 볼 소재", write.PICK_SYSTEM)
        cfg = config.load_config()
        self.assertTrue({"buzz", "life", "warm"} <= {f["name"] for f in cfg["news"]["feeds"]})
        self.assertEqual(sum(f.get("share", 0) for f in cfg["news"]["feeds"]), cfg["news"]["candidates_for_pick"])

    def test_captions_use_script_words_when_tts_words_garbled(self):
        """12-08: edge-tts가 날짜 앞뒤에서 '1월 10일. 전'·'일. 전도연의'처럼 깨진 단어를 줘 자막에 '전 일.'이 나옴."""
        from pipeline.motion import caption_chunks
        t = "시상식은 1월 10일. 전도연의 첫 골든글로브 트로피가 나올까요?"
        w = [(0.1, .5, "시상식은"), (0.7, .5, "1월 10일. 전"), (1.5, .5, "일. 전도연의"), (2.4, .2, "첫"),
             (2.6, .5, "골든글로브"), (3.2, .5, "트로피가"), (3.8, .5, "나올까요")]
        ch = caption_chunks(w, t, 4.6)
        shown = " ".join(x for c in ch for _t, x in c["words"])
        self.assertEqual(shown, t)
        starts = [tt for c in ch for tt, _x in c["words"]]
        self.assertEqual(starts, sorted(starts))
        self.assertAlmostEqual(starts[4], 2.4)

    def test_number_scene_does_not_count_dates(self):
        """12-11: 날짜 '11일'이 0부터 세어 올라가며 '7일'이 잠깐 보임 → 날짜·순위·연도는 세지 않는다."""
        from pipeline.motion import _counts_up, _parse_number
        for big, want in [("11일", False), ("2026년", False), ("3위", False), ("2027", False),
                          ("5100만원", True), ("4800원", True), ("1,500만원", True), ("25%", True), ("320만", True)]:
            _pre, val, suf, _d, _c = _parse_number(big)
            self.assertEqual(_counts_up(suf, val), want, big)

    def test_artist_notice_sentence_is_shortened(self):
        """12-15: 저작자 칸의 안내 문장이 숏츠 화면에 그대로 나오던 문제."""
        from pipeline import media
        self.assertEqual(media._artist("This file comes from <a>LG Electronics's official Flickr</a>. This account is"),
                         "LG Electronics's official Flickr")
        self.assertEqual(media._artist("<a>Martin Kraft</a>"), "Martin Kraft")
        self.assertEqual(media._artist("BruceBlaus. When using this image in external sources it can be cited as"),
                         "BruceBlaus")
        self.assertEqual(media._artist("J. R. Smith"), "J. R. Smith")
        self.assertEqual(media._artist(""), "")


if __name__ == "__main__":
    unittest.main()
