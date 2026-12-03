"""Regression checks for the 2026-11-30 production review.

Each test pins one failure seen in real runs (outbox/runs records) or one structural change:
masked refusals, unrecognized credit exhaustion, budget timeouts reported as stage timeouts,
history that counted unpublished drafts, candidates lost between attempts, and sheet repairs.
"""

import json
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


if __name__ == "__main__":
    unittest.main()
