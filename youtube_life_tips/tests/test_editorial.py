import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw
from editorial import demo_storyboard_grid, normalize_storyboard_grid, validate_script, validate_comprehension
from render_daily import (PHOTO_HEIGHT, PHOTO_TOP, break_cost, checked_text_lines, crossfade, fitted_text, fonts,
                          load_panels, overlay_for_scene, place_photo, scene_layers, scene_panels, subtitle_lines,
                          subtitle_pages, validate_layout, word_starts)
import codex_mailbox as mailbox
from reliability import atomic_json
from video_limits import validate_duration


class EditorialTests(unittest.TestCase):
    def test_opening_frame_keeps_hook_and_later_frames_use_scene_heading(self):
        panel = Image.new("RGB", (720, 1280), "black")
        def header(index, heading):
            return overlay_for_scene(panel, "설명", "셔츠 단추가 커버 입구로", index,
                                     *fonts(), heading=heading).crop((0, 100, 720, 260))
        self.assertIsNone(ImageChops.difference(header(0, "첫 제목"), header(0, "다른 제목")).getbbox())
        self.assertIsNotNone(ImageChops.difference(header(1, "첫 제목"), header(1, "다른 제목")).getbbox())
        self.assertIsNone(ImageChops.difference(header(0, "첫 제목"), header(1, "셔츠 단추가 커버 입구로")).getbbox())

    def test_scene_split_cannot_drop_transition_words(self):
        plan = {"spoken_script": "세탁과 건조를 마친 뒤 물을 뿌려보세요.", "scenes": [
            {"narration": "물을 뿌려보세요.", "visual_action": "마른 옷에 물을 뿌린다"}]}
        with self.assertRaisesRegex(ValueError, "complete spoken_script"):
            validate_script(plan)
        plan["scenes"][0]["narration"] = plan["spoken_script"]
        validate_script(plan)

    def test_generic_flow_approval_without_transition_evidence_fails(self):
        with self.assertRaises(ValueError):
            validate_comprehension({"viewer_recap": "세탁 후 확인한다", "flow_pass": True})
        review = {"viewer_recap": "세탁 후 물방울로 추가 처리 여부를 판단한다", "transition_checks": [
            {"from_scene": i, "to_scene": i + 1, "clear": True, "evidence": "세탁과 건조를 마친 뒤"}
            for i in range(1, 4)]}
        validate_comprehension(review)
        broken = copy.deepcopy(review)
        broken["transition_checks"][1]["clear"] = False
        with self.assertRaises(ValueError):
            validate_comprehension(broken)

    def test_original_truncated_hook_is_reflowed_without_losing_words(self):
        hook, caption, small = fonts()
        text = "가을에 꺼낸 고어텍스 재킷, 겉감이 젖는다고 바로 발수제를 덧바르세요?"
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        lines, font = fitted_text(draw, text, hook, 630, 2, 36, "hook")
        self.assertEqual(" ".join(lines), text)
        self.assertLessEqual(len(lines), 2)
        self.assertGreaterEqual(font.size, 36)
        with self.assertRaises(ValueError):
            fitted_text(draw, text * 5, hook, 630, 2, 36, "hook")

    def test_six_scenes_and_all_five_transitions_are_supported(self):
        plan = {"hook": "확인하세요", "spoken_script": " ".join(["설명"] * 6),
                "scenes": [{"narration": "설명", "caption": "한 가지 행동", "visual_action": "행동"} for _ in range(6)],
                "storyboard_grid": {"columns": 2, "rows": 3}}
        validate_script(plan)
        validate_layout(plan)
        review = {"viewer_recap": "앞 행동을 마친 뒤 다음 행동", "scene_count": 6, "transition_checks": [
            {"from_scene": i, "to_scene": i + 1, "clear": True, "evidence": "앞 행동을 마친 뒤"} for i in range(1, 6)]}
        validate_comprehension(review, 6)
        with self.assertRaises(ValueError):
            validate_comprehension(review, 4)

    def test_review_scene_count_must_match_the_approved_plan(self):
        review = {"viewer_recap": "앞 행동을 마친 뒤 다음 행동", "scene_count": 9,
                  "transition_checks": [
                      {"from_scene": i, "to_scene": i + 1, "clear": True, "evidence": "다음 행동"}
                      for i in range(1, 10)]}
        with self.assertRaisesRegex(ValueError, "scene_count must match"):
            validate_comprehension(review, 10)

    def test_latest_editorial_review_comes_from_ready_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            (run_dir / "review.json").write_text("{}", encoding="utf-8")
            (run_dir / "final-review-2.json").write_text("{}", encoding="utf-8")
            atomic_json(run_dir / "editorial-ready.json", {"review": "final-review-2.json"})
            self.assertEqual(mailbox.latest_editorial_review_path(run_dir), (run_dir / "final-review-2.json").resolve())

    def test_eight_scenes_require_four_distinct_storyboard_rows(self):
        plan = {"hook": "확인하세요", "spoken_script": " ".join(["설명"] * 8),
                "scenes": [{"narration": "설명", "caption": "다음 행동", "visual_action": "행동"}
                           for _ in range(8)],
                "storyboard_grid": {"columns": 2, "rows": 4}}
        validate_layout(plan)
        plan["storyboard_grid"]["rows"] = 3
        with self.assertRaisesRegex(ValueError, "one panel per scene"):
            validate_layout(plan)

    def test_twelve_photo_scenes_keep_their_own_panel_and_full_action_area(self):
        grid = demo_storyboard_grid(12)
        self.assertEqual(grid, {"columns": 2, "rows": 2, "sheets": 3})
        plan = {"hook": "헌 티셔츠가 가방으로", "storyboard_grid": grid,
                "scenes": [{"heading": "앞뒤 조각을 묶어요", "caption": "같은 위치의 앞뒤 조각을 묶어요",
                            "narration": "같은 위치의 앞뒤 조각을 묶어요."} for _ in range(12)]}
        validate_layout(plan)
        with tempfile.TemporaryDirectory() as tmp:
            colors = [(40 + i * 12, 70, 120) for i in range(12)]
            for sheet in range(3):
                board = Image.new("RGB", (1086, 1448), "white")
                draw = ImageDraw.Draw(board)
                for cell in range(4):
                    row, column = divmod(cell, 2)
                    draw.rectangle((column * 543 + 6, row * 724 + 6,
                                    (column + 1) * 543 - 7, (row + 1) * 724 - 7), fill=colors[sheet * 4 + cell])
                board.save(Path(tmp) / f"storyboard-{sheet + 1}.png")
            panels = scene_panels(Path(tmp), plan)
            self.assertEqual(len(panels), 12)
            for i, panel in enumerate(panels):
                canvas, photo, offset = scene_layers(panel)
                # A portrait cell fills the whole 780px photo box height instead of a 448px landscape strip.
                self.assertEqual(photo.height, PHOTO_HEIGHT)
                scene = place_photo(canvas, photo, offset)
                self.assertEqual(scene.getpixel((360, PHOTO_TOP + PHOTO_HEIGHT // 2)), colors[i])
                frame = overlay_for_scene(scene, "첫 번째 줄\n두 번째 줄", "제목", i, *fonts(), 12, "앞뒤 조각을 묶어요")
                box = (0, PHOTO_TOP, 720, PHOTO_TOP + PHOTO_HEIGHT)
                self.assertIsNone(ImageChops.difference(scene, frame).crop(box).getbbox())

    def test_subtitles_reproduce_the_narration_and_follow_word_timings(self):
        narration = "먼저 뚜껑의 접착면을 닦아요. 그다음 봉지 입구를 걸고 뚜껑을 닫으면 냄새가 덜 새요."
        words = [{"text": token.strip(".,"), "start": 0.4 * i, "end": 0.4 * i + 0.3}
                 for i, token in enumerate(narration.split())]
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        _, subtitle_font, _ = fonts()
        pages = subtitle_pages(narration, words, 6.0, draw, subtitle_font)
        self.assertEqual(" ".join(page["text"] for page in pages), narration)
        self.assertGreaterEqual(len(pages), 2)
        self.assertEqual(pages[0]["start"], 0.0)
        # The second sentence starts its own page at the voice time of its first word.
        second = narration.split().index("그다음")
        self.assertEqual(pages[1]["start"], round(0.4 * second, 3))
        self.assertEqual(pages[-1]["end"], 6.0)
        for page in pages:
            self.assertLessEqual(len(checked_text_lines(draw, page["text"], subtitle_font, 632, 2, "subtitle")), 2)
        # Without boundary data the timing falls back to text length, never to a missing page.
        fallback = word_starts(narration.split(), None, 6.0)
        self.assertEqual(fallback[0], 0.0)
        self.assertTrue(all(a <= b for a, b in zip(fallback, fallback[1:])))

    def test_subtitle_pages_and_lines_break_at_phrase_boundaries(self):
        """2026-12-01: width-filled pages showed "그 막에 덜 / 달라붙고요" and "조금씩 나오는 / 상태로"."""
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        _, subtitle_font, _ = fonts()
        cases = {
            "뜨거운 김 속에서 익히기 시작하면 겉쪽 흰자가 빨리 굳어 그 막에 덜 달라붙고요.":
                ["뜨거운 김 속에서 익히기 시작하면", "겉쪽 흰자가 빨리 굳어 그 막에 덜 달라붙고요."],
            "불을 끄고 뜸 들이지 말고 뚜껑 가장자리로 김이 조금씩 나오는 상태로 계속 쪄주세요.":
                ["불을 끄고 뜸 들이지 말고", "뚜껑 가장자리로 김이 조금씩 나오는 상태로 계속 쪄주세요."],
            "달걀 껍질에 흰자가 붙어 같이 뜯기는 일, 익히는 순서를 바꾸면 줄일 수 있어요.":
                ["달걀 껍질에 흰자가 붙어 같이 뜯기는 일,", "익히는 순서를 바꾸면 줄일 수 있어요."],
        }
        for narration, expected in cases.items():
            pages = subtitle_pages(narration, None, 6.0, draw, subtitle_font)
            self.assertEqual([page["text"] for page in pages], expected)
        # A sentence that fits on one page is never split.
        self.assertEqual(len(subtitle_pages("물부터 끓여 김을 올리세요.", None, 3.0, draw, subtitle_font)), 1)
        # Inside a page, the line break avoids leaving an adverb or a number at a line end.
        for text in ("겉쪽 흰자가 빨리 굳어 그 막에 덜 달라붙고요.", "다 찐 달걀은 집게로 바로 얼음물에 옮겨 15분 식혀요."):
            lines = subtitle_lines(text, draw, subtitle_font)
            self.assertEqual(len(lines), 2)
            self.assertEqual(" ".join(lines), text)
            self.assertLess(break_cost(lines[0].split()[-1]), 6.0, lines)

    def test_breaks_keep_phrases_that_lack_a_particle_or_ending_together(self):
        """2026-12-02: "반 / 센티", "새어 / 나와", "바느질 / 자국", "씻을 ‖ 땐" and "열 수 / 있는" still split."""
        bound = [("반", "센티쯤"), ("시간", "반에서"), ("새어", "나와"), ("눌러", "주면"), ("씻을", "땐"), ("수", "있는"),
                 ("빨대", "밖에서"), ("잡고", "있어야"), ("넣지", "마세요"), ("이십사", "시간"), ("3밀리미터", "정도로")]
        leaning = [("바느질", "자국"), ("올린", "천"), ("식용", "베이킹소다를"), ("입는", "티셔츠"), ("냄새", "때문에")]
        free = [("물을", "반"), ("고기는", "결을"), ("버섯에서", "나온"), ("종이를", "반으로"), ("펼쳐지고,", "바닥의")]
        for word, following in bound:
            self.assertEqual(break_cost(word, following), 6.0, (word, following))
        for word, following in leaning:
            self.assertEqual(break_cost(word, following), 3.0, (word, following))
        for word, following in free:
            self.assertLessEqual(break_cost(word, following), 1.5, (word, following))
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        _, subtitle_font, _ = fonts()
        # A page whose only fitting line break splits a phrase ends elsewhere, and a page still ends at the comma.
        cases = {
            "끝에 바짝 대면 녹은 접착제가 새어 나와 겉에 자국이 남을 수 있어요.":
                [["끝에 바짝 대면", "녹은 접착제가 새어 나와"], ["겉에 자국이 남을 수 있어요."]],
            "450그램 정도는 한 시간 반에서 두 시간쯤 걸리지만, 크기와 지방에 따라 달라요.":
                [["450그램 정도는 한 시간 반에서", "두 시간쯤 걸리지만,"], ["크기와 지방에 따라 달라요."]],
            "바닥에 고인 물이 없어졌을 때 식용유 반 작은술을 넣어 고루 묻혀요.":
                [["바닥에 고인 물이 없어졌을 때"], ["식용유 반 작은술을", "넣어 고루 묻혀요."]],
        }
        for narration, expected in cases.items():
            pages = subtitle_pages(narration, None, 6.0, draw, subtitle_font)
            self.assertEqual([subtitle_lines(page["text"], draw, subtitle_font) for page in pages], expected)

    def test_scene_change_dissolves_the_photo_but_switches_text_at_once(self):
        """2026-12-02 pm: a whole-frame blend overlapped the two scenes' subtitles at 10.0 s and 40.0 s."""
        scenes = []
        for i, (color, text) in enumerate((("red", "이전 장면 자막이에요."), ("blue", "다음 장면 자막이에요."))):
            canvas, photo, offset = scene_layers(Image.new("RGB", (600, 900), color))
            scenes.append(overlay_for_scene(place_photo(canvas, photo, offset), text, "제목", i, *fonts(), 2,
                                            f"장면 {i + 1}"))
        outgoing, incoming = scenes
        frame = crossfade(outgoing, incoming, 0.5)
        photo_box = (0, PHOTO_TOP, 720, PHOTO_TOP + PHOTO_HEIGHT)
        difference = ImageChops.difference(frame, incoming)
        # Heading, subtitle and counter are exactly the incoming scene's; only the photo box is mixed.
        self.assertIsNone(difference.crop((0, 0, 720, PHOTO_TOP)).getbbox())
        self.assertIsNone(difference.crop((0, PHOTO_TOP + PHOTO_HEIGHT, 720, 1280)).getbbox())
        red, _, blue = frame.getpixel((360, PHOTO_TOP + PHOTO_HEIGHT // 2))
        self.assertTrue(100 < red < 160 and 100 < blue < 160, (red, blue))
        self.assertIsNotNone(ImageChops.difference(frame, incoming).crop(photo_box).getbbox())

    def test_shifted_storyboard_row_divider_does_not_leak_next_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "storyboard.png"
            board = Image.new("RGB", (1024, 1536), "white")
            draw = ImageDraw.Draw(board)
            boundaries = [0, 370, 745, 1095, 1536]
            colors = ["red", "green", "blue", "yellow"]
            for row, color in enumerate(colors):
                draw.rectangle((0, boundaries[row] + 6, 1023, boundaries[row + 1] - 7), fill=color)
            board.save(path)
            panels = load_panels(path, columns=2, rows=4)
            self.assertEqual(len(panels), 8)
            middle_of_third_row = panels[5].getpixel((360, 640))
            self.assertGreater(middle_of_third_row[2], 200)
            for y in range(0, 1280, 8):
                for x in range(0, 720, 8):
                    red, green, blue = panels[5].getpixel((x, y))
                    self.assertFalse(red > 200 and green > 200 and blue < 80)

    def test_three_line_caption_does_not_hide_the_bottom_of_the_instruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "storyboard.png"
            panel = Image.new("RGB", (500, 400), "blue")
            ImageDraw.Draw(panel).rectangle((0, 350, 499, 399), fill="red")
            board = Image.new("RGB", (1000, 2000))
            for row in range(5):
                for x in (0, 500):
                    board.paste(panel, (x, row * 400))
            board.save(path)
            scene = load_panels(path, columns=2, rows=5)[0]
            frame = overlay_for_scene(scene, "첫 번째 줄\n두 번째 줄\n세 번째 줄", "짧은 제목", 0, *fonts())
            def visible_red(image):
                return sum(count for count, (red, green, blue) in image.getcolors(image.width * image.height)
                           if red >= 200 and green <= 30 and blue <= 30)
            before, after = visible_red(scene), visible_red(frame)
            self.assertGreater(before, 1000)
            self.assertGreaterEqual(after, before * 0.9)

    def test_duration_range_is_inclusive(self):
        validate_duration(65)
        validate_duration(90)
        for seconds in (50, 60, 64.9, 90.1):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                validate_duration(seconds)

    def test_caption_overflow_and_unbroken_long_word_are_rejected(self):
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        _, font, _ = fonts()
        for text in ("물방울 확인 " * 30, "가" * 80):
            with self.subTest(text=text), self.assertRaises(ValueError):
                checked_text_lines(draw, text, font, 575, 3, "caption")

    def test_short_headline_and_explicit_line_breaks_keep_all_words(self):
        draw = ImageDraw.Draw(Image.new("RGB", (720, 1280)))
        font, _, _ = fonts()
        text = "고어텍스가 젖으면\n발수제부터?"
        lines = checked_text_lines(draw, text, font, 630, 2, "hook")
        self.assertEqual(lines, text.splitlines())
        self.assertTrue(all(draw.textlength(line, font=font) <= 630 for line in lines))

    def test_overflow_is_revised_and_reviewed_before_media_generation(self):
        plan = {"date": "2026-10-26", "season": "가을", "topic_strategy": "seasonal",
                "topic": "test", "title": "test", "category_choice_reason": "의류와 식품을 비교함",
                "format": "technique", "materials": [{"item": "물", "at_home": True}],
                "viewer_value": {"common_approach": "a", "better_decision": "b", "why_it_matters": "c", "new_insight": "d",
                                 "decision_points": [{"when": "first", "do": "check", "result": "known"},
                                                     {"when": "second", "do": "act", "result": "resolved"}]},
                "hook": "긴 설명 " * 80, "spoken_script": "설명 다음 설명",
                "scenes": [{"narration": n, "caption": "짧은 설명", "visual_action": "행동"} for n in ("설명", "다음 설명")],
                "sources": [{"title": "source", "url": "https://example.org"}] * 2}
        fixed = {**plan, "hook": "먼저 확인하세요"}
        review = dict.fromkeys(("approved", "selection_rule_pass", "category_balance_pass", "originality_pass", "sources_verified",
                               "safety_pass", "usefulness_pass", "novelty_pass", "density_pass", "flow_pass", "naturalness_pass"), True)
        review.update(usefulness_reason="a", novelty_reason="new", density_reason="two useful decisions", flow_reason="b", naturalness_reason="natural speech",
                      problem_relevance_score=4, practical_payoff_score=4, surprise_score=4, watch_worthiness_score=4,
                      problem_relevance_reason="common", practical_payoff_reason="useful", surprise_reason="new",
                      watch_worthiness_reason="worthwhile", viewer_recap="앞 행동 뒤 확인",
                      scene_count=2,
                      transition_checks=[{"from_scene": 1, "to_scene": 2, "clear": True, "evidence": "다음 설명"}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stages = []
            def stage(root, run, name, prompt, **kwargs):
                stages.append(name)
                path = run / (name + ".json")
                atomic_json(path, fixed if name.startswith("main-refine") else review)
                return path
            prompts = {"review": str(root / "draft.json"), "main_approve": "repair"}
            with patch.object(mailbox, "call_codex", side_effect=stage):
                result = mailbox.refine_editorial_plan(plan, date(2026, 10, 26), root, root, prompts, None)
                # The runner owns the mechanical storyboard grid derived from the scene count.
                self.assertEqual(result, normalize_storyboard_grid(fixed))
                self.assertEqual(result["storyboard_grid"], {"columns": 2, "rows": 2, "sheets": 1})
                self.assertEqual(stages, ["main-refine-1", "final-review-1"])
                mailbox.refine_editorial_plan(fixed, date(2026, 10, 26), root, root, prompts, None)
                self.assertEqual(len(stages), 2)

    def test_short_tts_narration_is_revised_before_image_generation(self):
        day = date(2026, 10, 26)
        plan = {"date": day.isoformat(), "season": mailbox.season_for(day),
                "topic_strategy": "seasonal", "topic": "test", "hook": "확인하세요", "title": "test",
                "category_choice_reason": "의류와 식품을 비교함",
                "format": "technique", "materials": [{"item": "물", "at_home": True}],
                "viewer_value": {"common_approach": "a", "better_decision": "b", "why_it_matters": "c", "new_insight": "d",
                                 "decision_points": [{"when": "first", "do": "check", "result": "known"},
                                                     {"when": "second", "do": "act", "result": "resolved"}]},
                "spoken_script": "먼저 확인합니다. 다음 행동을 합니다.",
                "scenes": [{"narration": "먼저 확인합니다.", "caption": "먼저 확인", "visual_action": "확인"},
                           {"narration": "다음 행동을 합니다.", "caption": "다음 행동", "visual_action": "행동"}],
                "sources": [{"title": "source", "url": "https://example.org"}] * 2}
        revised = copy.deepcopy(plan)
        revised["spoken_script"] = "먼저 상태를 확인합니다. 다음 행동을 하고 결과를 확인합니다."
        revised["scenes"][0]["narration"] = "먼저 상태를 확인합니다."
        revised["scenes"][1]["narration"] = "다음 행동을 하고 결과를 확인합니다."
        review = dict.fromkeys(("approved", "selection_rule_pass", "category_balance_pass", "originality_pass", "sources_verified",
                               "safety_pass", "usefulness_pass", "novelty_pass", "density_pass", "flow_pass", "naturalness_pass"), True)
        review.update(usefulness_reason="a", novelty_reason="new", density_reason="two useful decisions", flow_reason="b", naturalness_reason="natural speech",
                      problem_relevance_score=4, practical_payoff_score=4, surprise_score=4, watch_worthiness_score=4,
                      problem_relevance_reason="common", practical_payoff_reason="useful", surprise_reason="new",
                      watch_worthiness_reason="worthwhile", viewer_recap="확인 후 행동",
                      scene_count=2,
                      transition_checks=[{"from_scene": 1, "to_scene": 2, "clear": True,
                                          "evidence": "확인한 다음 행동"}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def stage(_root, run, name, _prompt, **_kwargs):
                path = run / f"{name}.json"
                atomic_json(path, revised if name == "main-refine-1" else review)
                return path
            with patch.object(mailbox, "measure_narration_duration", side_effect=[
                    ValueError("narration duration 50.0s is outside the 65-90s Short range"), 75]) as measure, \
                 patch.object(mailbox, "call_codex", side_effect=stage) as codex:
                result = mailbox.refine_editorial_plan(plan, day, root, root,
                                                       {"review": "draft.json", "main_approve": "repair"},
                                                       None, check_duration=True)
            self.assertEqual(result, normalize_storyboard_grid(revised))
            self.assertEqual(measure.call_count, 2)
            self.assertEqual(codex.call_count, 2)

    def test_unchanged_editorial_repair_stops_without_spending_a_second_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = {"date": "2026-10-26"}
            path = root / "broken.json"
            atomic_json(path, broken)
            with patch.object(mailbox, "call_codex", return_value=path) as call:
                with self.assertRaisesRegex(mailbox.WorkflowSkipped, "repair attempts exhausted"):
                    mailbox.refine_editorial_plan(broken, date(2026, 10, 26), root, root,
                                                 {"review": "review", "main_approve": "repair"}, None)
                self.assertEqual(call.call_count, 1)
