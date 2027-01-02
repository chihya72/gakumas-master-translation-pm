"""Offline update decisions. All repository, network and publish operations are fakes."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import solver_subscription as update


class WheelReleaseTagTests(unittest.TestCase):
    def test_numeric_version_and_legacy_tag(self):
        refs = ["older refs/tags/v3.6.9-wheel-58fb09", "new refs/tags/v3.6.10-wheel",
                "other refs/tags/v3.6.10-wheel-test", "ignore refs/tags/v3.7.0-wheel-abc"]
        self.assertEqual(update.wheel_release_tag(refs), ("v3.6.10-wheel", "new"))

    def test_commit_suffix_wins_at_same_version_and_prefers_peeled(self):
        tag = "v3.6.7-wheel-58fb09"
        refs = ["old refs/tags/v3.6.7-wheel", f"object refs/tags/{tag}",
                f"58fb09abc refs/tags/{tag}^{{}}", "other refs/tags/v3.6.7-wheel-58fb09-test"]
        for order in (refs, reversed(refs)):
            with self.subTest(order=type(order).__name__):
                self.assertEqual(update.wheel_release_tag(order), (tag, "58fb09abc"))

    def test_same_base_uses_published_release_not_commit_sort_order(self):
        refs = ["ff2200a refs/tags/v3.6.7-wheel-ff2200", "1e45ab0 refs/tags/v3.6.7-wheel-1e45ab"]
        with patch.object(update, "public_bytes", return_value=b'{"tag_name":"v3.6.7-wheel-1e45ab"}'):
            self.assertEqual(update.wheel_release_tag(refs), ("v3.6.7-wheel-1e45ab", "1e45ab0"))
        with patch.object(update, "public_bytes", return_value=b'{"tag_name":"v3.6.6-wheel"}'):
            with self.assertRaisesRegex(ValueError, "does not match"):
                update.wheel_release_tag(refs)

    def test_full_tag_reaches_release_source(self):
        tag = "v3.6.7-wheel-58fb09"
        with patch.object(update, "git", return_value=f"58fb09abc refs/tags/{tag}"), \
                patch.object(update, "remote", side_effect=["fork", "upstream"]):
            self.assertEqual(update.sources(), dict(tag=tag, tag_commit="58fb09abc",
                                                   fork_main="fork", upstream="upstream"))


class CandidateScopeTests(unittest.TestCase):
    def test_check_all_candidates_before_evaluating_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp)
            root = outer / "input.json"
            root.write_bytes(b"{}")
            with patch.object(update, "contents", return_value=(1, 91, 27, b"")), \
                    patch.object(update.bench, "card_names", return_value={}), \
                    patch.object(update, "selection_history", return_value={}), \
                    patch.object(update.audit, "Master") as master, \
                    patch.object(update.bench, "compile_probe", return_value="probe"), \
                    patch.object(update.bench, "check_alpha", side_effect=[[{"ok": True}], [{"ok": False}]]) as check:
                master.return_value.tables = {"cards": []}
                report = {}
                with self.assertRaisesRegex(ValueError, "alpha removal"):
                    update.evaluate(outer, dict(live=root, fork=root, upstream=root), report, outer, None)
                self.assertEqual(check.call_count, 2)
                self.assertEqual(set(report["alpha"]), {"fork", "upstream"})


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / "master"
        self.feed = self.work / "gkms_texture_data"
        self.asset = self.feed / update.ASSET
        self.asset.parent.mkdir(parents=True)
        self.before = b'{"revision":2}'
        self.asset.write_bytes(self.before)
        self.report_path = self.work / "build" / "solver-update" / "report.json"
        self.commits = dict(tag="v3.6.6-wheel", tag_commit="tagged", fork_main="new", upstream="other")
        self.inputs = dict(head="local", workspace="work")
        self.report = dict(inputs=self.inputs, engines=dict(release_probe="replayed"))
        self.manifest = dict(tag_name="v2", assets=[dict(
            browser_download_url="https://cf.gakumas.cn/gkms_solver_data/v2/solver-v1.json")])
        self.start(patch.object(update, "WHEEL", self.work))
        self.git = self.start(patch.object(update, "git", side_effect=self.local_git))
        self.remote = self.start(patch.object(update, "remote", return_value="local"))
        self.object = self.start(patch.object(subprocess, "check_output", return_value=self.before))
        self.online = self.start(patch.object(update, "urlopen"))
        self.online.side_effect = self.responses()
        self.start(patch.object(update, "sources", return_value=self.commits))
        self.start(patch.object(update, "inputs_for", return_value=self.inputs))
        self.start(patch.object(update, "merge_core", return_value=("tree", {})))
        self.build = self.start(patch.object(update, "build", return_value=self.asset))
        self.audit = self.start(patch.object(update, "evaluate", return_value=None))
        self.write = self.start(patch.object(update.audit, "write_report"))
        self.start(patch.object(update.audit, "summary", return_value=[]))

    def start(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def responses(self, data=None):
        return [io.BytesIO(json.dumps(self.manifest).encode()), io.BytesIO(data or self.before)]

    def test_windows_timeout_retry_still_checks_asset(self):
        self.online.side_effect = [update.URLError(TimeoutError("connect")), io.BytesIO(b"other")]
        self.object.side_effect = [self.before, json.dumps(self.manifest).encode()]
        with patch.object(update.os, "name", "nt"):
            with self.assertRaisesRegex(ValueError, "public solver data differs"):
                update.check_reference(self.feed, self.before, self.report, required=True)
        self.assertEqual(self.report["reference"]["state"], "mismatch")

    @staticmethod
    def local_git(repo, action, *args):
        if action == "rev-parse":
            return "local"
        if action == "branch":
            return "master"
        if action == "status":
            return ""
        raise AssertionError(action)

    def check(self, *, publish=False, cache=False):
        if cache:
            self.report_path.parent.mkdir(parents=True, exist_ok=True)
            self.report_path.write_text(json.dumps(dict(self.report, status="unchanged", core="ok",
                audits={"fork": {}}, reference={"state": "matched"})), encoding="utf8")
        args = ["solver_update.py", "--root", str(self.root)] + (["--publish"] if publish else [])
        with patch.object(update.sys, "argv", args):
            update.main()
        return self.write.call_args.args[1]

    def test_unpushed_clean_commit_blocks_both_returns(self):
        self.remote.return_value = "previous"
        for cache in (False, True):
            with self.subTest(cache=cache), self.assertRaisesRegex(ValueError, "unpushed"):
                self.check(publish=True, cache=cache)
            report = self.write.call_args.args[1]
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["reference"]["state"], "mismatch")
        self.audit.assert_called_once()
        self.online.assert_not_called()

    def test_cached_audit_checks_actual_content_at_same_revision(self):
        self.online.side_effect = self.responses(b'{"revision":2,"other":1}')
        with self.assertRaisesRegex(ValueError, "public solver data"):
            self.check(publish=True, cache=True)
        self.audit.assert_not_called()
        self.assertEqual(self.write.call_args.args[1]["reference"]["public_tag"], "v2")

    def test_cache_requires_current_online_match(self):
        report = self.check(publish=True, cache=True)
        self.audit.assert_not_called()
        self.assertEqual(self.online.call_count, 2)
        self.assertEqual(report["reference"]["state"], "matched")
        self.assertEqual(report["status"], "unchanged")

    def test_local_preview_survives_cdn_outage(self):
        self.online.side_effect = TimeoutError("CDN offline")
        self.object.side_effect = [self.before, subprocess.TimeoutExpired("pwsh.exe", 40)]
        report = self.check(cache=True)
        self.audit.assert_called_once()
        self.assertEqual({c.args[1] for c in self.build.call_args_list}, {"tree", "other"})
        self.assertEqual(report["status"], "local_only")
        self.assertEqual(report["reference"]["state"], "unverified")

    def test_read_timeout_rechecks_manifest_and_package(self):
        self.online.side_effect = [TimeoutError("read"), io.BytesIO(self.before)]
        self.object.side_effect = [self.before, json.dumps(self.manifest).encode()]
        with patch.object(update.os, "name", "nt"):
            update.check_reference(self.feed, self.before, self.report, required=True)
        self.assertEqual(self.report["reference"]["state"], "matched")

    def test_changed_preview_saves_local_candidate_without_push(self):
        self.manifest["tag_name"] = "v1"
        self.online.side_effect = self.responses()
        self.audit.return_value = "fork"
        report = self.check()
        self.assertEqual(report["status"], "preview")
        self.assertEqual(report["reference"]["state"], "mismatch")
        self.assertTrue((self.report_path.parent / "candidate-v3.json").exists())

    def test_unproven_existing_build_cannot_auto_publish_changes(self):
        self.report["engines"]["release_probe"] = "unavailable"
        with self.assertRaisesRegex(ValueError, "existing Wheel"):
            update.publish(self.root, self.feed, self.before, b'{"revision":3}', self.report)
        self.assertEqual(self.asset.read_bytes(), self.before)

    def test_completed_release_needs_matching_tag_and_fork(self):
        run = self.work / "build" / "261228-190845159"
        mobile = run / "wheel" / "dmm" / "src" / "ExamMobile"
        mobile.mkdir(parents=True)
        (mobile / "MobileEngine.cpp").touch()
        android = run / "release" / "wheel" / "android"
        android.mkdir(parents=True)
        (android / "output-metadata.json").write_text(json.dumps(
            dict(elements=[dict(versionName=self.commits["tag"])])), encoding="utf8")
        basis = dict(fork="tagged", upstream="old upstream", wheel="old adapter")
        (run / "sources.json").write_text(json.dumps(basis), encoding="utf8")
        self.assertIsNone(update.release_source(self.commits)[1])  # prepare-only
        (run / "release" / "sources.json").write_text(json.dumps(basis), encoding="utf8")
        self.assertIsNone(update.release_source(dict(self.commits, tag_commit="moved"))[1])
        info, selected = update.release_source(self.commits)
        self.assertEqual(selected, mobile)
        self.assertEqual(info["release_upstream"], "old upstream")
        self.assertEqual(info["release_wheel"], "old adapter")

    def test_edit_during_online_check_is_not_overwritten(self):
        def remote(repo, *args):
            if repo == self.root:
                self.asset.write_bytes(b"other edit")
            return "local"
        self.remote.side_effect = remote
        with self.assertRaisesRegex(ValueError, "No files overwritten"):
            update.publish(self.root, self.feed, self.before, b'{"revision":3}', self.report)
        self.assertEqual(self.asset.read_bytes(), b"other edit")

    def test_push_failure_identifies_local_commit(self):
        candidate = b'{"revision":3}'
        self.object.side_effect = [self.before, candidate]

        def git(repo, action, *args):
            if action == "commit":
                return ""
            if action == "rev-parse" and args == ("HEAD",) and self.asset.read_bytes() == candidate:
                return "pending" if repo == self.feed else "local"
            if action == "diff":
                return update.ASSET
            if action == "push":
                raise subprocess.CalledProcessError(1, "mock push")
            return self.local_git(repo, action, *args)

        self.git.side_effect = git
        with self.assertRaisesRegex(ValueError, "local feed commit pending"):
            update.publish(self.root, self.feed, self.before, candidate, self.report)
        self.assertEqual(self.report["local_commit"], "pending")

    def test_upstream_only_incompatibility_keeps_merged_diagnostic(self):
        def build(folder, *args):
            if folder.name == "upstream":
                raise update.CoreUpgrade("later layout")
            return self.asset
        self.build.side_effect = build
        report = self.check()
        self.assertEqual(report["candidate_errors"], {"upstream": "later layout"})
        self.assertEqual(set(self.audit.call_args.args[1]), {"live", "fork"})

    def test_actual_export_replays_only_legacy_supported_rows(self):
        rows = [dict(mode="Tower", goalMode=0), dict(mode="Tower", goalMode=1),
                dict(mode="LessonRefine", goalMode=0), dict(mode="AuditionRefine", goalMode=0),
                dict(mode="TourManual", goalMode=0), dict(mode="Seminar", goalMode=0),
                dict(mode="SeminarAudition", goalMode=0), dict(mode="Competition", goalMode=0)]
        mobile = self.work / "exported"
        files = dict(live="live", fork="new")
        with patch.object(update.bench, "compile_probe", return_value="probe") as compile_probe, \
                patch.object(update.bench, "replay", side_effect=[[dict(score=s, hp=1)] for s in (2, 1)]) as replay:
            update.replay_release(self.work, mobile, files, "fork", rows, self.report)
        self.assertEqual(compile_probe.call_args.kwargs["exported"], mobile)
        self.assertEqual(replay.call_args.args[2], rows[:1])
        self.assertEqual(self.report["engines"]["release_probe"], "failed")

    def test_incomparable_and_carry_objectives(self):
        new = dict(score=51, hp=10, targetMet=True, goalMode=1, tops=dict(carry=True, reward=3))
        old = dict(new, score=52, tops=dict(carry=True, reward=1))
        self.assertEqual(update.compare([new, new], [old, {"error": "old card missing"}]),
                         dict(wins=1, ties=0, losses=0, incomparable=1))
        self.assertEqual(update.compare([dict(new, targetMet=False)], [old])["losses"], 1)
        final = dict(new, tops=dict(last=True, section=10), drinks=0)
        self.assertEqual(update.compare([final], [dict(final, drinks=1)])["ties"], 1)


if __name__ == "__main__":
    unittest.main()
