"""Regression checks for the 2026-11-30 production review.

Each test pins one failure seen in real runs (outbox/runs records) or one structural change:
masked refusals, unrecognized credit exhaustion, budget timeouts reported as stage timeouts,
history that counted unpublished drafts, candidates lost between attempts, and sheet repairs.
"""

import json
import os
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import codex_mailbox as m
import topic_memory as memory
from reliability import RetryableError, atomic_json

NOW = datetime(2026, 11, 30, 15, tzinfo=m.KST)


def valid_review(scene_count=2):
    review = dict.fromkeys(("approved", "selection_rule_pass", "category_balance_pass", "originality_pass",
                            "sources_verified", "safety_pass", "usefulness_pass", "novelty_pass", "density_pass",
                            "flow_pass", "naturalness_pass"), True)
    review.update(usefulness_reason="a", novelty_reason="b", density_reason="c", flow_reason="d",
                  naturalness_reason="e", problem_relevance_score=4, practical_payoff_score=4, surprise_score=4,
                  watch_worthiness_score=4, problem_relevance_reason="a", practical_payoff_reason="b",
                  surprise_reason="c", watch_worthiness_reason="d", viewer_recap="recap", scene_count=scene_count,
                  transition_checks=[{"from_scene": i, "to_scene": i + 1, "clear": True, "evidence": "next"}
                                     for i in range(1, scene_count)])
    return review


class RunnerFailureClassificationTests(unittest.TestCase):
    def test_refusal_from_revision_is_reported_instead_of_a_date_error(self):
        """2026-11-21 pm: a duplicate-topic refusal was validated as a plan and logged as a date mismatch."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {"date": "2026-11-21", "hook": "긴 설명 " * 80, "scenes": []}
            refusal = root / "refusal.json"
            atomic_json(refusal, {"approved": False, "reason": "11-09 오후 기록과 핵심 실천이 같습니다"})
            with patch.object(m, "call_codex", return_value=refusal) as call:
                with self.assertRaises(m.WorkflowSkipped) as raised:
                    m.refine_editorial_plan(plan, date(2026, 11, 21), root, root,
                                            {"review": "review", "main_approve": "repair"}, None)
            message = str(raised.exception)
            self.assertIn("revision rejected the candidate: 11-09 오후 기록과 핵심 실천이 같습니다", message)
            self.assertNotIn("date does not match", message)
            self.assertTrue(message.startswith("editorial repair attempts exhausted:"))
            self.assertEqual(call.call_count, 1)

    def test_out_of_credits_is_a_quota_stop_not_a_generic_step_failure(self):
        """2026-11-30 pm: 'workspace is out of credits' was reported as an unexplained step failure."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = "\n".join(json.dumps(event) for event in (
                {"type": "thread.started"},
                {"type": "error", "message": "Your workspace is out of credits. Add credits to continue."},
                {"type": "turn.failed", "error": {"message": "Your workspace is out of credits. Add credits to continue."}},
            ))
            result = subprocess.CompletedProcess([], 1, output, "")
            with patch.object(m, "codex_executable", return_value=root / "codex.exe"), \
                 patch.object(m.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(m.WorkflowSkipped, "quota exhausted at scene-direction: Your workspace is out of credits"):
                    m.call_codex(root, root / "run", "scene-direction", "direct")

    def test_budget_cut_timeout_is_reported_as_release_budget_exhaustion(self):
        """Six 'Codex X timed out' skips were really the 60-minute release budget running out."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(m, "now_kst", return_value=NOW), \
                 patch.object(m, "codex_executable", return_value=root / "codex.exe"), \
                 patch.object(m.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 300)):
                with self.assertRaisesRegex(m.ImprovementLimitReached,
                                            "release time budget exhausted during main-refine-1"):
                    m.call_codex(root, root / "short", "main-refine-1", "repair", deadline=NOW + timedelta(minutes=5))
                with self.assertRaisesRegex(RetryableError, "Codex main-refine-1 timed out"):
                    m.call_codex(root, root / "long", "main-refine-1", "repair", deadline=NOW + timedelta(hours=2))


class TopicMemoryTests(unittest.TestCase):
    def make_root(self, tmp):
        root = Path(tmp)
        published = root / "work/daily/2026-11-28"
        published.mkdir(parents=True)
        atomic_json(published / "content.json", {"title": "두부조림 #Shorts",
                                                  "viewer_value": {"new_insight": "얼렸다 눌러 양념을 머금게 한다"}})
        atomic_json(published / "upload.json", {"video_id": "x"})
        skipped = root / "work/daily/2026-11-29"
        skipped.mkdir(parents=True)
        atomic_json(skipped / "content.json", {"title": "자동 초안 청바지 밑단", "viewer_value": {"new_insight": "미게시"}})
        sample = root / "work/samples/2026-11-30-offline-camera"
        sample.mkdir(parents=True)
        atomic_json(sample / "plan.json", {"title": "해외에서 인터넷 없이 메뉴판 번역하기"})
        (root / "EDITORIAL_BRIEF.md").write_text(
            "# 기준\n\n## 사용자가 반려한 소재\n\n- **2026-11-30, 치실로 케이크와 시나몬롤 반죽을 자르기:** 다른 소재 요청\n\n"
            "## 다음 절\n", encoding="utf-8")
        return root

    def test_history_counts_published_and_user_seen_work_but_not_automatic_drafts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            text = memory.format_history_index(root)
            self.assertIn("2026-11-28 [published] 두부조림", text)
            self.assertIn("[sample] 해외에서 인터넷 없이 메뉴판 번역하기", text)
            self.assertIn("[user-rejected] 2026-11-30, 치실로 케이크와 시나몬롤 반죽을 자르기", text)
            self.assertNotIn("자동 초안 청바지 밑단", text)
            excluded = memory.format_history_index(root, root / "work/daily/2026-11-28")
            self.assertNotIn("두부조림", excluded)

    def test_seen_script_without_a_title_field_still_enters_the_history(self):
        """12-02: the 11-10 Remotion drawer sample had only spokenScript, so a release reused its topic."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            remotion = root / "work/samples/2026-11-10-remotion"
            remotion.mkdir(parents=True)
            atomic_json(remotion / "metadata.json", {"fps": 15, "spokenScript": "뻑뻑한 나무 서랍, 양초로 부드럽게 해볼까요? "
                                                                                 "맞닿는 면에 얇게 바르는 방법이에요."})
            preview = root / "work/previews/2026-11-12-floss-hook-script"
            preview.mkdir(parents=True)
            (preview / "source-draft.txt").write_text("접착 후크 탭이 끊어졌나요? 치실을 써볼 수 있습니다.", encoding="utf-8")
            (root / "work/previews/crop-check").mkdir(parents=True)
            text = memory.format_history_index(root)
            self.assertIn("2026-11-10-remotion [sample] 뻑뻑한 나무 서랍, 양초로 부드럽게 해볼까요?", text)
            self.assertIn("맞닿는 면에 얇게 바르는 방법이에요.", text)
            self.assertIn("2026-11-12-floss-hook-script [preview] 접착 후크 탭이 끊어졌나요?", text)
            self.assertNotIn("crop-check", text)

    def test_manual_render_does_not_treat_its_own_shown_script_as_history(self):
        """12-02: the door-closer script was saved as a preview, and its review rejected it as a duplicate."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            preview = root / "work/previews/2026-12-02-door-closer"
            preview.mkdir(parents=True)
            plan = {"title": "현관문이 쾅 닫힌다면", "scenes": [{"narration": "a"}, {"narration": "b"}]}
            atomic_json(preview / "plan.json", plan)
            other = root / "work/previews/2026-12-01-other"
            other.mkdir(parents=True)
            atomic_json(other / "plan.json", {"title": "다른 미리보기 소재"})
            seen = {}

            def produce(plan, day, slot, root_, run_dir, day_dir, prompts, deadline):
                seen.update(prompts)
                raise m.WorkflowSkipped("stop after prompts")

            prompts = {"main_draft": "", "review": "", "main_audit": ""}
            with patch.object(m, "validate_plan"), patch.object(m, "validate_local_runtime"), \
                    patch.object(m, "build_prompts", return_value=prompts), \
                    patch.object(m, "produce_reviewed_video", side_effect=produce):
                with self.assertRaises(m.WorkflowSkipped):
                    m.render_selected_plan(preview / "plan.json", root / "work/samples/2026-12-02-door", root)
            self.assertNotIn("현관문이 쾅 닫힌다면", seen["review"])
            self.assertIn("다른 미리보기 소재", seen["review"])
            # Other releases still see the shown script as history.
            self.assertIn("현관문이 쾅 닫힌다면", memory.format_history_index(root))

    def test_manual_retry_does_not_treat_earlier_attempts_of_the_same_script_as_history(self):
        """12-02 evening: hem-tape-4 was rejected as a duplicate of hem-tape and hem-tape-2, its own failed attempts.

        Each retry needs a new folder (70-minute deadline, plan hash), so every retry after one failure met itself.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            preview = root / "work/previews/2026-12-02-hem-tape"
            preview.mkdir(parents=True)
            atomic_json(preview / "plan.json", {"title": "수선 테이프로 바지 기장 줄이기",
                                                "scenes": [{"narration": "a"}, {"narration": "b"}]})
            for name, title in (("2026-12-02-hem-tape", "바지 기장 첫 시도"), ("2026-12-02-hem-tape-2", "바지 기장 둘째 시도")):
                production = root / "work/samples" / name / "production"
                production.mkdir(parents=True)
                atomic_json(production / "manual-input.json", {"plan_sha256": name, "source": str(preview / "plan.json")})
                atomic_json(production / "approved.json", {"title": title, "topic": title})
            other = root / "work/samples/2026-12-01-other/production"
            other.mkdir(parents=True)
            atomic_json(other / "manual-input.json", {"plan_sha256": "x", "source": str(root / "work/previews/x/plan.json")})
            atomic_json(other / "approved.json", {"title": "다른 수동 샘플"})
            text = memory.format_history_index(root, (root / "work/samples/2026-12-02-hem-tape-4", preview))
            self.assertNotIn("바지 기장 첫 시도", text)
            self.assertNotIn("바지 기장 둘째 시도", text)
            self.assertIn("다른 수동 샘플", text)
            # A scheduled release still sees those attempts.
            self.assertIn("바지 기장 둘째 시도", memory.format_history_index(root, root / "work/daily/2026-12-03"))

    def test_remaking_a_hidden_manual_upload_does_not_meet_that_upload_as_a_duplicate(self):
        """12-03 hem-tape-16: the remake the user asked for was rejected as a duplicate of the version they hid."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_root(tmp)
            preview = root / "work/previews/2026-12-02-hem-tape"
            preview.mkdir(parents=True)
            atomic_json(preview / "plan.json", {"title": "바지 기장", "scenes": [{"narration": "a"}, {"narration": "b"}]})
            daily = root / "work/daily/2026-12-03-manual"
            atomic_json(daily / "upload.json", {"video_id": "hidden"})
            atomic_json(daily / "content.json", {"title": "숨긴 바지 기장 영상", "topic": "숨긴 바지 기장 영상"})
            atomic_json(daily / "production/manual-input.json", {"plan_sha256": "x", "source": str(preview / "plan.json")})
            remake = memory.format_history_index(root, (root / "work/samples/2026-12-03-hem-tape-17", preview))
            self.assertNotIn("숨긴 바지 기장 영상", remake)
            self.assertIn("숨긴 바지 기장 영상", memory.format_history_index(root, root / "work/daily/2026-12-04"))

    def test_watcher_restarts_when_any_project_module_changes(self):
        """Hashing only codex_mailbox.py left a topic_memory.py fix unloaded by the running watcher."""
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            (source / "codex_mailbox.py").write_text("a = 1\n", encoding="utf-8")
            (source / "topic_memory.py").write_text("b = 1\n", encoding="utf-8")
            before = m.watcher_source_digest(source)
            (source / "topic_memory.py").write_text("b = 2\n", encoding="utf-8")
            self.assertNotEqual(m.watcher_source_digest(source), before)

    def test_eligible_candidates_carry_over_and_failures_retire_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scores = {"problem_relevance": 4, "practical_payoff": 4, "surprise": 4, "watch_worthiness": 4}
            draft = {"status": "no_eligible_topic", "candidate_pool": [
                {"topic": "테니스공으로 바닥 자국 지우기", "status": "eligible", "scores": scores,
                 "evidence": ["https://a.example"]},
                {"topic": "양파망 배수구 덧망", "status": "eligible", "scores": {**scores, "surprise": 3}},
                {"topic": "치약 걸이", "status": "rejected", "scores": scores},
            ]}
            self.assertIsNone(memory.merge_draft_candidates(root, "2026-11-30", draft, NOW))
            offered = memory.offered_candidates(root, NOW)
            self.assertEqual([entry["topic"] for entry in offered], ["테니스공으로 바닥 자국 지우기"])
            self.assertIn("테니스공으로 바닥 자국 지우기", memory.format_pool(root, NOW))
            selected = memory.merge_draft_candidates(root, "2026-12-01", {"candidate_pool": [
                {"topic": "테니스공으로 바닥 자국 지우기", "status": "selected", "scores": scores}]}, NOW)
            self.assertTrue(selected)
            self.assertEqual(memory.offered_candidates(root, NOW), [])
            memory.mark_pool(root, selected, "eligible", "2026-12-01", "time budget", NOW)
            self.assertEqual(len(memory.offered_candidates(root, NOW)), 1)
            memory.mark_pool(root, selected, "eligible", "2026-12-02", "time budget", NOW)
            self.assertEqual(memory.offered_candidates(root, NOW), [])
            self.assertEqual(memory.load_pool(root)[selected]["status"], "rejected")
            self.assertEqual(memory.offered_candidates(root, NOW + timedelta(days=30)), [])


class LoopBoundTests(unittest.TestCase):
    def test_retry_before_the_attempt_counter_still_counts_toward_the_limit(self):
        """A transient error raised before attempt += 1 used to retry every 20 seconds until the cutoff."""
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, "now_kst", return_value=NOW), \
             patch.object(m, "send_result_email", return_value=None):
            root = Path(tmp)
            request = {"date": "2026-11-30", "slot": "pm", "attempt": 0}
            report = m.retry_report(date(2026, 11, 30), request, RetryableError("timed out"), root)
            self.assertEqual(report["status"], "retry_pending")
            self.assertEqual(request["attempt"], 1)
            self.assertGreaterEqual(datetime.fromisoformat(report["next_attempt_at_kst"]) - NOW, timedelta(seconds=60))
            request["attempt"] = m.MAX_ATTEMPTS
            self.assertEqual(m.retry_report(date(2026, 11, 30), request, RetryableError("timed out"), root)["status"],
                             "failed")

    def test_pool_entry_is_retired_after_three_releases_ignore_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scores = {"problem_relevance": 4, "practical_payoff": 4, "surprise": 4, "watch_worthiness": 4}
            memory.merge_draft_candidates(root, "r0", {"candidate_pool": [
                {"topic": "테니스공 바닥 자국", "status": "eligible", "scores": scores}]}, NOW)
            for release in ("r1", "r1", "r2"):
                self.assertIn("테니스공 바닥 자국", memory.format_pool(root, NOW, release))
            # Re-listing it as eligible keeps the count; the third distinct release is the last offer.
            memory.merge_draft_candidates(root, "r2", {"candidate_pool": [
                {"topic": "테니스공 바닥 자국", "status": "eligible", "scores": scores}]}, NOW)
            self.assertIn("테니스공 바닥 자국", memory.format_pool(root, NOW, "r3"))
            self.assertEqual(memory.format_pool(root, NOW, "r4"), "")


class FormatBalanceTests(unittest.TestCase):
    def upload(self, root, key, when, title, fmt=None):
        folder = root / "work/daily" / key
        folder.mkdir(parents=True)
        content = {"title": title}
        if fmt:
            content["format"] = fmt
        atomic_json(folder / "content.json", content)
        atomic_json(folder / "upload.json", {"published_at_kst": when})

    def test_recent_uploads_are_listed_newest_first_and_a_format_streak_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.upload(root, "2026-11-28", "2026-11-28T07:00:00+09:00", "두부조림", "technique")
            self.upload(root, "2026-11-30-manual", "2026-11-30T19:22:07+09:00", "휴지심 노즐", "reuse")
            self.upload(root, "2026-11-29", "2026-11-29T07:00:00+09:00", "우유갑 받침", "reuse")
            text = memory.format_balance(root)
            self.assertLess(text.index("휴지심 노즐"), text.index("우유갑 받침"))
            self.assertLess(text.index("우유갑 받침"), text.index("두부조림"))
            self.assertIn("2 of the three newest uploads are 'reuse'", text)
            # The release being produced is not part of its own balance.
            self.assertNotIn("휴지심 노즐", memory.format_balance(root, root / "work/daily/2026-11-30-manual"))

    def test_unrecorded_formats_are_left_for_classification_without_a_false_streak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.upload(root, "2026-11-27", "2026-11-27T07:00:00+09:00", "포토스캐너")
            self.upload(root, "2026-11-28", "2026-11-28T07:00:00+09:00", "두부조림", "technique")
            text = memory.format_balance(root)
            self.assertIn("2026-11-27 | unrecorded | 포토스캐너", text)
            self.assertNotIn("already show a streak", text)


class StoryboardSheetTests(unittest.TestCase):
    def test_failed_scene_numbers_come_from_the_audit_list_or_its_issue_text(self):
        self.assertEqual(m.failed_scene_numbers({"failed_scenes": [5, 99]}, 8), [5])
        self.assertEqual(m.failed_scene_numbers({"issues": ["4·6·8번 장면에서 홈이 돌출 막대로 보입니다"]}, 8), [4, 6, 8])
        self.assertEqual(m.failed_scene_numbers({"issues": ["Scene 3 hides the hand"]}, 8), [3])
        self.assertEqual(m.failed_scene_numbers({"issues": ["65~90초 범위"]}, 8), [])

    def test_runner_copies_a_generated_sheet_the_sandbox_could_not_save(self):
        """2026-11-30 sample and both 12-01 sheets: the sandbox denies the session any read of CODEX_HOME."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "codex-home"
            (home / "generated_images/01abc-thread").mkdir(parents=True)
            (home / "generated_images/other-thread").mkdir(parents=True)
            Image.new("RGB", (1086, 1448), "orange").save(home / "generated_images/01abc-thread/exec-1.png")
            Image.new("RGB", (1086, 1448), "black").save(home / "generated_images/other-thread/exec-2.png")
            log = root / "developer-image-2.log"
            log.write_text(json.dumps({"type": "thread.started", "thread_id": "01abc-thread"}) + "\n", encoding="utf-8")
            target = root / "daily/storyboard-2.png"
            with patch.object(m, "codex_environment", return_value={"CODEX_HOME": str(home)}):
                source = m.collect_generated_image(root, log, target)
                self.assertEqual(source.parent.name, "01abc-thread")
                with Image.open(target) as copied:
                    self.assertEqual(copied.getpixel((5, 5)), (255, 165, 0))
                log.write_text(json.dumps({"type": "thread.started", "thread_id": "missing"}) + "\n", encoding="utf-8")
                self.assertIsNone(m.collect_generated_image(root, log, root / "daily/storyboard-3.png"))

    def test_handoff_replaces_a_session_substitute_but_never_a_repaired_sheet_on_resume(self):
        """11-30 sample: a session rewrote the PNG as base64; a resumed run must keep a later repair."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "runs"
            run_dir.mkdir()
            home = root / "codex-home"
            (home / "generated_images/t1").mkdir(parents=True)
            Image.new("RGB", (1086, 1448), "orange").save(home / "generated_images/t1/exec-1.png")
            (run_dir / "developer-image-1.log").write_text(
                json.dumps({"type": "thread.started", "thread_id": "t1"}) + "\n", encoding="utf-8")
            sheet = root / "daily/storyboard-1.png"
            sheet.parent.mkdir()
            Image.new("RGB", (1086, 1448), "gray").save(sheet)  # the session's own substitute file
            with patch.object(m, "codex_environment", return_value={"CODEX_HOME": str(home)}):
                record = m.hand_off_generated_image(root, run_dir, "developer-image-1", sheet, fresh=True)
                self.assertEqual(Path(record["copied_by_runner_from"]).parent.name, "t1")
                with Image.open(sheet) as saved:
                    self.assertEqual(saved.getpixel((5, 5)), (255, 165, 0))
                Image.new("RGB", (1086, 1448), "green").save(sheet)  # a targeted repair replaced it
                again = m.hand_off_generated_image(root, run_dir, "developer-image-1", sheet, fresh=False)
                self.assertEqual(again, record)
                with Image.open(sheet) as kept:
                    self.assertEqual(kept.getpixel((5, 5)), (0, 128, 0))
                sheet.unlink()  # a resumed run whose sheet is missing copies it again
                m.hand_off_generated_image(root, run_dir, "developer-image-1", sheet, fresh=False)
                self.assertTrue(sheet.is_file())

    def test_identical_second_sheet_is_rejected_as_duplicate_art(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day_dir = root / "work/daily/2026-11-30"
            day_dir.mkdir(parents=True)
            Image.new("RGB", (1086, 1448), "blue").save(day_dir / "storyboard-1.png")
            Image.new("RGB", (1086, 1448), "blue").save(day_dir / "storyboard-2.png")
            with self.assertRaisesRegex(m.WorkflowSkipped, "duplicates"):
                m.validate_new_storyboard(day_dir / "storyboard-2.png", day_dir, root)

    def test_visual_repair_edits_only_the_sheet_holding_the_failed_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "work/mailbox/runs/2026-11-30"
            day_dir = root / "work/daily/2026-11-30"
            run_dir.mkdir(parents=True)
            day_dir.mkdir(parents=True)
            Image.new("RGB", (1086, 1448), "blue").save(day_dir / "storyboard-1.png")
            Image.new("RGB", (1086, 1448), "red").save(day_dir / "storyboard-2.png")
            first = (day_dir / "storyboard-1.png").read_bytes()
            stages = []

            def stage(_root, run, name, prompt, **kwargs):
                stages.append(name)
                self.assertIn("scenes 5-8", prompt)
                self.assertIn("scene(s) 6", prompt)
                self.assertEqual(kwargs["image"], day_dir / "storyboard-2.png")
                Image.new("RGB", (1086, 1448), "green").save(day_dir / "storyboard-2-visual-repair-1.png")
                path = run / f"{name}.json"
                atomic_json(path, {"status": "ok", "built_in_imagegen_edit_called": True})
                return path

            with patch.object(m, "call_codex", side_effect=stage):
                m.repair_storyboard(root, run_dir, day_dir, {"failed_scenes": [6], "issues": ["6번 장면 손 방향"]},
                                    1, scene_count=8)
            self.assertEqual(stages, ["developer-visual-repair-1-s2"])
            self.assertEqual((day_dir / "storyboard-1.png").read_bytes(), first)
            with Image.open(day_dir / "storyboard-2.png") as edited:
                self.assertEqual(edited.getpixel((10, 10)), (0, 128, 0))
            self.assertTrue((day_dir / "repairs/before-visual-1/storyboard-2.png").exists())
            self.assertTrue((run_dir / "visual-repair-1-s2-receipt.json").exists())


class SessionReadingTests(unittest.TestCase):
    def test_sessions_read_the_short_rules_not_the_incident_history(self):
        """12-03: every review and audit read the 45 KB incident log and resent it each command (500-800k tokens)."""
        day = date(2026, 12, 3)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompts = m.build_prompts(day, root / "run", root / "day")
        for role in ("main_draft", "review", "main_audit", "developer_image"):
            self.assertIn("PRODUCTION_RULES.md", prompts[role])
            self.assertIn("Do not read PRODUCTION_FAILURES.md", prompts[role])
        rules = m.ROOT / "PRODUCTION_RULES.md"
        # A gate, not a style limit: growing this file back into a history log brings the token cost back.
        self.assertLess(rules.stat().st_size, 8000)


class DiscoveryMemoryTests(unittest.TestCase):
    def test_discovery_gets_a_short_rejection_summary_instead_of_raw_research_files(self):
        """11-17~12-03: discovery read work/research/*.json raw (stale rejection files and the 89 KB pool)."""
        now = datetime(2026, 12, 3, 15, tzinfo=m.KST)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool = {
                "a": {"topic": "귤 상자 선별", "status": "rejected", "reason": "실익 " * 200,
                      "updated_at_kst": (now - timedelta(days=1)).isoformat()},
                "b": {"topic": "오래된 반려", "status": "rejected", "reason": "old",
                      "updated_at_kst": (now - timedelta(days=40)).isoformat()},
                "c": {"topic": "쓸 만한 후보", "status": "eligible", "reason": "ok",
                      "updated_at_kst": now.isoformat()},
            }
            atomic_json(memory.pool_path(root), pool)
            text = memory.format_recent_rejections(root, now)
            self.assertIn("귤 상자 선별", text)
            self.assertNotIn("오래된 반려", text)
            self.assertNotIn("쓸 만한 후보", text)
            self.assertLess(len(text.splitlines()[-1]), 160)
            prompts = m.build_prompts(date(2026, 12, 3), root / "run", root / "day")
        self.assertIn("Do not read files under work/research/", prompts["main_draft"])
        self.assertNotIn("Read recent work/research/*.json", prompts["main_draft"])


class PlanFieldGateTests(unittest.TestCase):
    def plan(self, **changes):
        plan = {"spoken_script": "이 테이프는 다이소에서 살 수 있어요. 단을 접어요.", "format": "repair",
                "materials": [{"item": "다리미", "at_home": True},
                              {"item": "다림질용 수선 테이프", "at_home": False, "where_to_get": "다이소",
                               "said_in_narration": "이 테이프는 다이소에서 살 수 있어요."}]}
        plan.update(changes)
        return plan

    def test_an_item_a_household_may_lack_must_come_with_where_to_get_it_in_the_narration(self):
        """12-03: the user hid the hem-tape video because it never said where to buy the tape."""
        m.validate_materials(self.plan())
        missing_line = self.plan(spoken_script="단을 접어요.")
        with self.assertRaisesRegex(ValueError, "where to get"):
            m.validate_materials(missing_line)
        no_store = self.plan()
        no_store["materials"][1]["where_to_get"] = ""
        with self.assertRaisesRegex(ValueError, "where viewers can get"):
            m.validate_materials(no_store)
        with self.assertRaisesRegex(ValueError, "materials"):
            m.validate_materials(self.plan(materials=[]))
        m.validate_materials(self.plan(spoken_script="단을 접어요.", materials=[{"item": "다리미", "at_home": True}]))

    def test_a_revision_that_drops_owned_fields_gets_them_back(self):
        """hem-tape-5 and -14: the editorial revision returned the plan without format, status and user_feedback."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = {"date": "2026-12-03", "title": "t", "spoken_script": "a b", "format": "repair",
                    "status": "approved_by_user", "user_feedback": "메모",
                    "scenes": [{"narration": "a", "caption": "a", "visual_action": "a"},
                               {"narration": "b", "caption": "b", "visual_action": "b"}]}
            revised = {key: value for key, value in plan.items() if key not in m.OWNED_PLAN_FIELDS}
            revised["scenes"] = [dict(scene) for scene in plan["scenes"]]
            revised["scenes"][1]["narration"] = "b2"

            def stage(_root, run_dir_, name, _prompt, **_kwargs):
                path = run_dir_ / f"{name}.json"
                if name == "final-review-0":
                    atomic_json(path, {"approved": False})
                elif name == "main-refine-1":
                    atomic_json(path, revised)
                else:
                    atomic_json(path, valid_review(2))
                return path

            with patch.object(m, "call_codex", side_effect=stage), patch.object(m, "validate_plan"), \
                    patch("render_daily.validate_layout"):
                approved = m.refine_editorial_plan(plan, date(2026, 12, 3), run_dir, run_dir,
                                                   {"review": "review", "main_approve": "repair"}, None)
            self.assertEqual(approved["scenes"][1]["narration"], "b2")
            self.assertEqual((approved["format"], approved["status"], approved["user_feedback"]),
                             ("repair", "approved_by_user", "메모"))

    def test_plan_without_a_recorded_format_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "format"):
            with patch.object(m, "validate_script"):
                plan = {"date": "2026-12-03", "topic": "t", "hook": "h", "title": "t", "category_choice_reason": "c",
                        "viewer_value": {"common_approach": "a", "better_decision": "b", "why_it_matters": "c",
                                         "new_insight": "d", "decision_points": [{"when": "w", "do": "d", "result": "r"}]},
                        "scenes": [{"narration": "a", "caption": "a"}, {"narration": "b", "caption": "b"}],
                        "sources": [{"title": "a", "url": "https://a"}, {"title": "b", "url": "https://b"}]}
                m.validate_plan(plan, date(2026, 12, 3))


class SlotFieldTests(unittest.TestCase):
    """12-03: none of 22 cooking videos was hidden; 14 of 40 others were. 11-05~11-16 made no food video at all.
    12-04: the user lifted the morning food-only field; the evening release still rotates without food."""

    def test_morning_is_open_and_evening_rotates_through_every_other_field(self):
        start = date(2026, 12, 4)
        self.assertIsNone(m.slot_field(start, "am"))
        evening = [m.slot_field(start + timedelta(days=offset), "pm") for offset in range(len(m.PM_FIELDS))]
        self.assertEqual(sorted(evening), sorted(m.PM_FIELDS))
        self.assertIsNone(m.slot_field(start, "manual"))
        self.assertNotIn(m.FOOD_FIELD, m.PM_FIELDS)

    def test_a_draft_outside_its_slot_field_is_rejected(self):
        day = date(2026, 12, 4)
        self.assertIsNone(m.slot_field_problem({"field": m.FOOD_FIELD}, day, "am"))
        self.assertIsNone(m.slot_field_problem({"field": "청소"}, day, "am"))
        self.assertIn("evening field", m.slot_field_problem({"field": m.FOOD_FIELD}, day, "pm"))
        self.assertIsNone(m.slot_field_problem({"field": m.PM_FIELDS[0]}, day, "pm"))
        self.assertIsNone(m.slot_field_problem({}, day, "manual"))

    def test_prompts_name_the_slot_field_and_the_common_situation_rule(self):
        day = date(2026, 12, 4)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            am = m.build_prompts(day, root / "run", root / "day", "am")
            pm = m.build_prompts(day, root / "run", root / "day", "pm")
        self.assertIn("SLOT FIELD: none for a morning release", am["main_draft"])
        self.assertIn(m.slot_field(day, "pm"), am["main_draft"])
        self.assertIn("never fail it for a record or preference they do not ask for", am["review"])
        self.assertIn(f"SLOT FIELD: {m.slot_field(day, 'pm')}", pm["main_draft"])
        self.assertIn("never teaches food", pm["review"])
        for prompts in (am, pm):
            self.assertIn("COMMON SITUATION", prompts["main_draft"])
            self.assertIn("COMMON SITUATION", prompts["review"])


class ManualRetryReuseTests(unittest.TestCase):
    """12-02~03 hem-tape: 14 retries of one script repeated the editorial review and redrew every sheet."""

    def make_plan(self, scene_count=2, **changes):
        scenes = [{"narration": f"n{i}", "caption": f"c{i}", "visual_action": f"v{i}"} for i in range(1, scene_count + 1)]
        plan = {"date": "2026-12-03", "title": "바지 기장", "spoken_script": " ".join(s["narration"] for s in scenes),
                "scenes": scenes, "sources": [{"title": "a", "url": "https://a"}], "user_feedback": "첫 메모"}
        for index, value in changes.pop("visual", {}).items():
            scenes[index]["visual_action"] = value
        for index, value in changes.pop("narration", {}).items():
            scenes[index]["narration"] = value
        plan.update(changes)
        return m.normalize_storyboard_grid(plan)

    def make_attempt(self, root, name, plan_file, approved, audit=None, sheets=()):
        folder = root / "work/samples" / name
        production = folder / "production"
        production.mkdir(parents=True)
        atomic_json(production / "manual-input.json", {"plan_sha256": "x", "source": str(plan_file)})
        atomic_json(production / "main-approve.json", approved)
        atomic_json(production / "approved.json", approved)
        atomic_json(production / "final-review-1.json", valid_review(len(approved["scenes"])))
        atomic_json(production / "editorial-ready.json", {"plan_sha256": m.plan_hash(approved),
                                                          "review": "final-review-1.json", "narration_seconds": 70})
        for number, color in sheets:
            Image.new("RGB", (1086, 1448), color).save(folder / f"storyboard-{number}.png")
        if audit is not None:
            atomic_json(production / "audit.json", audit)
            later = (production / "audit.json").stat().st_mtime
            for path in [production / "approved.json", *folder.glob("storyboard-*.png")]:
                os.utime(path, (later - 60, later - 60))
        return folder

    def test_editorial_approval_is_reused_when_only_the_picture_direction_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            earlier = self.make_attempt(root, "hem-13", plan_file, self.make_plan())
            current = self.make_plan(visual={1: "새 구도"}, date="2026-12-04", user_feedback="둘째 메모")
            run_dir = root / "work/samples/hem-15/production"
            run_dir.mkdir(parents=True)
            with patch.object(m, "measure_narration_duration", return_value=72.0):
                used = m.reuse_editorial_approval(current, [earlier], run_dir)
            self.assertEqual(used, earlier / "production/final-review-1.json")
            self.assertEqual(m.latest_editorial_review_path(run_dir).name, "final-review-reused.json")
            with patch.object(m, "call_codex", side_effect=AssertionError("review must not run again")), \
                    patch.object(m, "validate_plan"), patch("render_daily.validate_layout"):
                self.assertEqual(m.refine_editorial_plan(current, date(2026, 12, 4), root, run_dir, {}, None), current)

    def test_changed_wording_is_reviewed_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            earlier = self.make_attempt(root, "hem-14", plan_file, self.make_plan())
            current = self.make_plan(narration={1: "빨래 뒤에도"}, spoken_script="n1 빨래 뒤에도")
            run_dir = root / "work/samples/hem-15/production"
            run_dir.mkdir(parents=True)
            with patch.object(m, "measure_narration_duration", return_value=72.0):
                self.assertIsNone(m.reuse_editorial_approval(current, [earlier], run_dir))
            self.assertFalse((run_dir / "editorial-ready.json").exists())

    def test_only_sheets_whose_scenes_passed_the_last_audit_are_copied(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            audit = {"approved": False, "failed_scenes": [6],
                     "checks": {"scenes_match_plan": False, "no_visual_defects": False}}
            earlier = self.make_attempt(root, "hem-13", plan_file, self.make_plan(8), audit,
                                        sheets=((1, "blue"), (2, "red")))
            current = self.make_plan(8, visual={5: "펼친 여유분 위에 테이프"})
            day_dir = root / "work/samples/hem-15"
            run_dir = day_dir / "production"
            run_dir.mkdir(parents=True)
            self.assertEqual(m.reuse_audited_sheets(current, [earlier], run_dir, day_dir), [1])
            self.assertTrue((day_dir / "storyboard-1.png").is_file())
            self.assertFalse((day_dir / "storyboard-2.png").exists())
            receipt = json.loads((run_dir / "developer-image-1.json").read_text(encoding="utf-8"))
            self.assertTrue(receipt["built_in_imagegen_called"])
            self.assertFalse((run_dir / "developer-image-2.json").exists())
            # The copy is the same art as the earlier attempt: allowed only because it was reused on purpose.
            with self.assertRaisesRegex(m.WorkflowSkipped, "duplicates"):
                m.validate_new_storyboard(day_dir / "storyboard-1.png", day_dir, root)
            self.assertEqual(len(m.validate_new_storyboard(day_dir / "storyboard-1.png", day_dir, root,
                                                           m.reused_storyboard_digests(run_dir))), 64)

    def test_a_sheet_repaired_after_its_last_audit_is_not_reused(self):
        """hem-tape-14 repaired sheet 1 and ran out of credits before the audit could see it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            audit = {"approved": False, "failed_scenes": [6],
                     "checks": {"scenes_match_plan": False, "no_visual_defects": False}}
            earlier = self.make_attempt(root, "hem-14", plan_file, self.make_plan(8), audit,
                                        sheets=((1, "blue"), (2, "red")))
            later = (earlier / "production/audit.json").stat().st_mtime + 60
            os.utime(earlier / "storyboard-1.png", (later, later))
            day_dir = root / "work/samples/hem-15"
            (day_dir / "production").mkdir(parents=True)
            self.assertEqual(m.reuse_audited_sheets(self.make_plan(8), [earlier], day_dir / "production", day_dir), [])

    def test_a_picture_failure_without_scene_numbers_vouches_for_no_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            audit = {"approved": False, "issues": ["그림이 지시와 다르다"],
                     "checks": {"scenes_match_plan": False, "no_visual_defects": True}}
            earlier = self.make_attempt(root, "hem-12", plan_file, self.make_plan(8), audit,
                                        sheets=((1, "blue"), (2, "red")))
            day_dir = root / "work/samples/hem-15"
            (day_dir / "production").mkdir(parents=True)
            self.assertEqual(m.reuse_audited_sheets(self.make_plan(8), [earlier], day_dir / "production", day_dir), [])

    def test_reuse_source_must_be_an_attempt_of_the_same_plan_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = self.make_attempt(root, "door-2", root / "work/previews/door/plan.json", self.make_plan())
            with self.assertRaisesRegex(ValueError, "another plan file"):
                m.manual_reuse_sources(root / "work/previews/hem/plan.json", [other], root)

    def test_render_plan_seeds_a_new_attempt_once_before_production(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan_file = root / "work/previews/hem/plan.json"
            plan_file.parent.mkdir(parents=True)
            current = self.make_plan(visual={1: "새 구도"})
            atomic_json(plan_file, current)
            earlier = self.make_attempt(root, "hem-13", plan_file, self.make_plan())
            seen = {}

            def produce(plan, day, slot, root_, run_dir, day_dir, prompts, deadline):
                seen["marker"] = json.loads((run_dir / "editorial-ready.json").read_text(encoding="utf-8"))
                raise m.WorkflowSkipped("stop after seeding")

            with patch.object(m, "validate_plan"), patch.object(m, "validate_local_runtime"), \
                    patch.object(m, "build_prompts", return_value={"main_draft": "", "review": "", "main_audit": ""}), \
                    patch.object(m, "measure_narration_duration", return_value=72.0), \
                    patch.object(m, "produce_reviewed_video", side_effect=produce):
                with self.assertRaises(m.WorkflowSkipped):
                    m.render_selected_plan(plan_file, root / "work/samples/hem-15", root, reuse_from=[earlier])
            self.assertEqual(seen["marker"]["review"], "final-review-reused.json")
            seeded = json.loads((root / "work/samples/hem-15/production/reuse-seeded.json").read_text(encoding="utf-8"))
            self.assertEqual(seeded["sources"], [str(earlier.resolve())])


if __name__ == "__main__":
    unittest.main()
