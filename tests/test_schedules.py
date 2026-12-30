import json
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from oubi_cryptomator import VaultError
from oubi_duplicates import DuplicateError
from oubi_schedule import ScheduleError, Schedules, cron_matches, parse_cron, schedule_folder, vault_credential
from oubi_web import App, execute_schedule, release_schedule, reserve_schedule, run_scheduled_operations, write_json_file


class CronTests(unittest.TestCase):
    def test_range_list_step_and_sunday(self):
        rule = parse_cron("0,15-45/15 3 * * 7")
        self.assertTrue(cron_matches(rule, datetime(2026, 11, 22, 3, 15)))
        self.assertFalse(cron_matches(rule, datetime(2026, 11, 23, 3, 15)))
        self.assertFalse(cron_matches(rule, datetime(2026, 11, 22, 3, 20)))

    def test_two_restricted_day_fields_match_either(self):
        rule = parse_cron("0 3 25 11 0")
        self.assertTrue(cron_matches(rule, datetime(2026, 11, 25, 3)))
        self.assertTrue(cron_matches(rule, datetime(2026, 11, 22, 3)))
        self.assertFalse(cron_matches(rule, datetime(2026, 11, 21, 3)))

    def test_invalid_fields(self):
        for expression in ("@daily", "60 * * * *", "*/0 * * * *", "* * * * 8", "50-20 * * * *"):
            with self.subTest(expression=expression), self.assertRaises(ScheduleError):
                parse_cron(expression)

    def test_schedule_folder_preserves_significant_whitespace(self):
        for value in (" album", "album ", " ", "trip/ photos ", ""):
            self.assertEqual(schedule_folder(value), value)
        for invalid in (" /../other", "album\n", "album\r", "\ud800"):
            with self.assertRaises(ScheduleError):
                schedule_folder(invalid)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "schedules.json"
        self.reserve = Mock(return_value=True)
        self.execute = Mock(return_value=337)
        self.release = Mock()
        self.report = Mock()
        self.scheduler = self.make_scheduler()
        self.addCleanup(self.scheduler.close)

    def make_scheduler(self):
        return Schedules(self.path, write_json_file, self.reserve, self.execute, self.release, self.report)

    def run_slot(self, now):
        self.scheduler.queue_due(now)
        self.wait_for_worker()

    def wait_for_worker(self):
        with self.scheduler.lock:
            worker = self.scheduler.worker
        if worker:
            worker.join(timeout=2)
            self.assertFalse(worker.is_alive())

    def test_wait_then_run_once_and_persist_result(self):
        self.scheduler.add("* * * * *", "images", "photos/trip", "both", None)
        with self.assertRaises(ScheduleError):
            self.scheduler.add("* * * * *", "images", "../photos", "tag", None)
        now = datetime.now().astimezone()
        self.reserve.return_value = False
        self.run_slot(now)
        self.assertTrue(self.scheduler.public()[0]["pending"])
        self.execute.assert_not_called()
        self.reserve.return_value = True
        self.run_slot(now)
        self.run_slot(now)
        self.execute.assert_called_once()
        result = self.make_scheduler().public()[0]
        self.assertEqual(result["result"], 337)
        self.assertIsInstance(result["last_run"], int)

    def test_waiting_run_survives_restart_but_completed_and_cancelled_runs_do_not(self):
        self.reserve.return_value = False
        now = datetime.now().astimezone()
        expression = f"{now.minute} {now.hour} * * *"
        id_ = self.scheduler.add(expression, "images", " trip", "tag", None)
        self.run_slot(now)
        self.scheduler.close()
        self.scheduler = self.make_scheduler()
        self.addCleanup(self.scheduler.close)
        self.assertTrue(self.scheduler.public()[0]["pending"])
        self.reserve.return_value = True
        self.run_slot(now + timedelta(minutes=5))
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args[0]["folder"], " trip")
        self.assertFalse(self.make_scheduler().public()[0]["pending"])
        self.reserve.return_value = False
        self.scheduler.run_now(id_)
        self.wait_for_worker()
        self.scheduler.close()
        restored = self.make_scheduler()
        self.addCleanup(restored.close)
        self.assertTrue(restored.public()[0]["pending"])
        restored.stop_now(id_)
        self.assertFalse(self.make_scheduler().public()[0]["pending"])

    def test_isolate_damaged_entry_and_preserve_original(self):
        id_ = self.scheduler.add("* * * * *", "images", "trip", "tag", None)
        raw = json.loads(self.path.read_text())
        raw["b" * 32] = dict(raw[id_], cron="broken")
        write_json_file(self.path, raw)
        original = self.path.read_bytes()
        with patch("oubi_schedule.NamedTemporaryFile", side_effect=OSError("disk full")):
            failed = self.make_scheduler()
            self.assertTrue(failed.load_failed)
            self.report.assert_called_once_with(481)
            self.assertEqual(self.path.read_bytes(), original)
        restored = self.make_scheduler()
        self.assertEqual(restored.invalid, [2])
        self.assertEqual([rule["id"] for rule in restored.public()], [id_])
        backup, = self.path.parent.glob("schedules-damaged-*.json")
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(self.path.read_text())), {id_})
        self.assertFalse(self.make_scheduler().invalid)

    def test_worker_creation_failure_retains_queue_and_allows_retry(self):
        id_ = self.scheduler.add("* * * * *", "images", "", "tag", None)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("busy")):
            with self.assertRaises(ScheduleError) as error:
                self.scheduler.run_now(id_)
        self.assertEqual(error.exception.code, 480)
        self.assertIsNone(self.scheduler.worker)
        self.assertTrue(self.make_scheduler().public()[0]["pending"])
        self.run_slot(datetime.now().astimezone())
        self.execute.assert_called_once()

    def test_run_now_coalesces_clicks_and_keeps_the_cron_time(self):
        next_hour = (datetime.now().astimezone() + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        expression = f"0 {next_hour.hour} * * *"
        id_ = self.scheduler.add(expression, "images", "trip", "duplicates", None)

        self.reserve.return_value = False
        for _ in range(2):
            self.scheduler.run_now(id_)
            self.wait_for_worker()
        self.assertTrue(self.scheduler.public()[0]["pending"])
        self.execute.assert_not_called()

        self.reserve.return_value = True
        self.execute.side_effect = lambda *args: self.scheduler.run_now(id_) or 337
        self.scheduler.run_now(id_)
        self.wait_for_worker()
        self.execute.assert_called_once()
        result = self.make_scheduler().public()[0]
        self.assertEqual(result["cron"], expression)
        self.assertEqual(result["result"], 337)
        self.assertFalse(result["pending"])
        self.assertNotIn("slot", json.loads(self.path.read_text())[id_])

        self.run_slot(next_hour)
        self.run_slot(next_hour)
        self.assertEqual(self.execute.call_count, 2)

    def test_credentials_are_private_and_password_replacement_unblocks(self):
        def credential(path, id_, operation, value):
            if operation == "decrypt":
                raise ScheduleError(328)
            return "sealed-secret"

        with patch("oubi_schedule.vault_credential", side_effect=credential):
            id_ = self.scheduler.add("* * * * *", "vault", "", "duplicates", "my secret")
            saved = self.path.read_text()
            self.assertNotIn("my secret", saved)
            self.assertIn("sealed-secret", saved)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("credential", self.scheduler.public()[0])
            self.run_slot(datetime.now().astimezone())
            self.assertTrue(self.scheduler.public()[0]["blocked"])
            self.scheduler.edit(id_, "0 2 * * *", "vault", None, "tag", "")
            self.assertTrue(self.scheduler.public()[0]["blocked"])
            with self.assertRaises(ScheduleError) as error:
                self.scheduler.run_now(id_)
            self.assertEqual(error.exception.code, 328)
            self.execute.assert_not_called()
            self.scheduler.replace_password(id_, "new secret")
            self.assertFalse(self.scheduler.public()[0]["blocked"])
            self.scheduler.reset(id_)
        self.assertEqual(json.loads(self.path.read_text()), {})

    def test_stop_cancels_the_queued_occurrence_before_remove(self):
        self.reserve.return_value = False
        id_ = self.scheduler.add("* * * * *", "images", "", "duplicates", None)
        now = datetime.now().astimezone()
        self.run_slot(now)
        with self.assertRaises(ScheduleError) as error:
            self.scheduler.reset(id_)
        self.assertEqual(error.exception.code, 372)
        with self.assertRaises(ScheduleError) as error:
            self.scheduler.edit(id_, "0 3 * * *", "images", "photos", "tag", None)
        self.assertEqual(error.exception.code, 373)
        self.scheduler.stop_now(id_)
        self.assertFalse(self.scheduler.public()[0]["pending"])
        self.reserve.return_value = True
        self.run_slot(now)
        self.execute.assert_not_called()
        self.run_slot(now + timedelta(minutes=2))
        self.execute.assert_called_once()

    def test_edit_persists_settings_and_preserves_run_history_and_vault_credentials(self):
        with patch("oubi_schedule.vault_credential", return_value="sealed") as credential:
            id_ = self.scheduler.add("0 2 * * *", "vault", "", "duplicates", "secret")
            self.scheduler.run_now(id_)
            self.wait_for_worker()
            last_run = self.scheduler.public()[0]["last_run"]
            credential.reset_mock()

            self.scheduler.edit(id_, "0  3 * * *", "vault", "Photos/Trips", "both", "")
            updated, = self.make_scheduler().public(vault_owner=True)
            self.assertIsNone(self.make_scheduler().public()[0]["folder"])
            self.assertEqual((updated["id"], updated["cron"], updated["folder"], updated["action"]),
                             (id_, "0 3 * * *", "Photos/Trips", "both"))
            self.assertEqual((updated["last_run"], updated["result"]), (last_run, 337))
            self.assertEqual(json.loads(self.path.read_text())[id_]["credential"], "sealed")
            credential.assert_not_called()

            with self.assertRaises(ScheduleError) as error:
                self.scheduler.edit(id_, "0 3 * * *", "vault", "/Photos/Trips", "both", None)
            self.assertEqual(error.exception.code, 325)
            self.assertEqual(self.scheduler.public(vault_owner=True)[0], updated)
            self.scheduler.edit(id_, "0 3 * * *", "vault", None, "both", "")
            self.assertEqual(self.scheduler.public(vault_owner=True)[0], updated)

            self.scheduler.edit(id_, "0 3 * * *", "images", "", "tag", None)
            self.assertNotIn("credential", json.loads(self.path.read_text())[id_])
            with self.assertRaises(ScheduleError) as error:
                self.scheduler.edit(id_, "0 3 * * *", "vault", "", "tag", None)
            self.assertEqual(error.exception.code, 165)
            self.scheduler.edit(id_, "0 3 * * *", "vault", "", "tag", "new password")
            credential.assert_called_once_with(self.path.parent, id_, "encrypt", "new password")
            self.assertEqual(self.make_scheduler().public()[0]["source"], "vault")

    def test_stop_interrupts_only_the_active_run_before_remove(self):
        id_ = self.scheduler.add("* * * * *", "images", "", "tag", None)

        def execute(rule, password, stopping, report):
            with self.assertRaises(ScheduleError) as error:
                self.scheduler.reset(id_)
            self.assertEqual(error.exception.code, 372)
            self.scheduler.stop_now(id_)
            self.assertTrue(stopping.is_set())
            self.assertTrue(self.scheduler.public()[0]["stopping"])
            return 336

        self.execute.side_effect = execute
        self.scheduler.run_now(id_)
        self.wait_for_worker()
        self.release.assert_called_once()
        saved = self.make_scheduler().public()[0]
        self.assertEqual(saved["result"], 336)
        self.assertFalse(saved["stopping"])
        self.assertFalse(self.scheduler.stopping.is_set())
        self.scheduler.reset(id_)
        self.assertEqual(self.make_scheduler().public(), [])

    def test_shutdown_interrupts_and_preserves_the_rule(self):
        started = threading.Event()
        def execute(rule, password, stopping, report):
            started.set()
            self.assertTrue(stopping.wait(timeout=2))
            return 336

        self.execute.side_effect = execute
        id_ = self.scheduler.add("0 2 * * *", "images", "", "duplicates", None)
        self.scheduler.run_now(id_)
        self.assertTrue(started.wait(timeout=2))
        self.scheduler.close()
        saved = self.make_scheduler().public()[0]
        self.assertEqual((saved["id"], saved["result"]), (id_, 336))

    def test_run_progress_is_visible_only_while_running(self):
        id_ = self.scheduler.add("0 2 * * *", "images", "", "duplicates", None)

        def execute(rule, password, stopping, report):
            self.assertEqual(self.scheduler.public()[0]["progress"], {"stage": 25})
            progress = {"step": "Checking image hashes", "detail": "", "percent": 35}
            report(progress)
            self.assertEqual(self.scheduler.public()[0]["progress"], progress)
            self.assertNotIn("progress", json.loads(self.path.read_text())[id_])
            return 337

        self.execute.side_effect = execute
        self.scheduler.run_now(id_)
        self.wait_for_worker()
        result = self.scheduler.public()[0]
        self.assertEqual(result["result"], 337)
        self.assertIsNone(result["progress"])

    def test_vault_progress_never_discloses_private_paths(self):
        public = []

        def execute(rule, password, stopping, report):
            report({"stage": 1, "step": "Now: tagging /Trip/secret.jpg", "detail": "/Trip/secret.jpg",
                    "percent": 50, "tag_scan": {"done": 1, "total": 2}})
            public.extend(self.scheduler.public())
            return 337

        self.execute.side_effect = execute
        with patch("oubi_schedule.vault_credential", return_value="fixture"):
            id_ = self.scheduler.add("* * * * *", "vault", "Trip", "tag", "fixture")
            self.scheduler.run_now(id_)
            self.wait_for_worker()
        self.assertNotIn("Trip", json.dumps(public))
        self.assertEqual(public[0]["progress"], {"stage": 1, "percent": 50, "tag_scan": {"done": 1, "total": 2}})
        self.assertEqual(self.scheduler.public(vault_owner=True)[0]["folder"], "Trip")

    def test_temporary_tpm_failure_does_not_suspend_rule(self):
        with patch("oubi_schedule.vault_credential", side_effect=["fixture", ScheduleError(365), "fixture"]):
            self.scheduler.add("* * * * *", "vault", "", "tag", "fixture")
            now = datetime.now().astimezone()
            self.run_slot(now)
            self.assertFalse(self.scheduler.public()[0]["blocked"])
            self.assertEqual(self.scheduler.public()[0]["result"], 365)
            self.run_slot(now + timedelta(minutes=1))
            self.execute.assert_called_once()

    @patch("oubi_schedule.local_tpm_available", return_value=True)
    @patch("oubi_schedule.subprocess.run")
    def test_tpm_secret_subprocess_uses_stdin_and_both_keys(self, run, available):
        run.return_value = SimpleNamespace(stdout=b"sealed")
        directory = self.path.parent
        self.assertEqual(vault_credential(directory, "rule", "encrypt", "my password"), "sealed")
        command = run.call_args.args[0]
        self.assertIn("--with-key=host+tpm2", command)
        self.assertIn("--tpm2-pcrs=7", command)
        self.assertIn("--tpm2-device=/dev/tpmrm0", command)
        self.assertNotIn("my password", command)
        self.assertEqual(run.call_args.kwargs["input"], b"my password")
        self.assertEqual(run.call_args.kwargs["env"]["SYSTEMD_CREDENTIAL_SECRET"],
                         str(directory / ".oubi-tpm" / "credential.secret"))
        run.side_effect = subprocess.CalledProcessError(1, command, stderr=b"private diagnostic")
        with self.assertRaises(ScheduleError) as error:
            vault_credential(directory, "rule", "decrypt", "sealed")
        self.assertEqual(error.exception.code, 328)

    @patch("oubi_schedule.request_tpm", return_value="oubi-tpm-v1:sealed")
    @patch("oubi_schedule.tpm_service_configured", return_value=True)
    @patch("oubi_schedule.local_tpm_available", return_value=False)
    def test_routes_credentials_by_format_and_reports_migration(self, direct, service, request):
        directory = self.path.parent
        encrypted = vault_credential(directory, "rule", "encrypt", "password")
        request.assert_called_once_with("encrypt", "rule", "password")
        request.return_value = "password"
        self.assertEqual(vault_credential(directory, "rule", "decrypt", encrypted), "password")
        request.assert_called_with("decrypt", "rule", encrypted)
        with self.assertRaises(ScheduleError) as error:
            vault_credential(directory, "rule", "decrypt", "original-systemd-credential")
        self.assertEqual(error.exception.code, 366)


class ScheduledWorkspaceTests(unittest.TestCase):
    def test_corrupt_duplicate_database_does_not_skip_identification(self):
        app = App()
        app.model_state = "ready"
        app.duplicate_results = Mock(side_effect=DuplicateError(276, error="damaged"))
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "trip").mkdir()
            (Path(root) / " trip").mkdir()
            workspace = SimpleNamespace(images=root, excluded=None)
            background = SimpleNamespace(paths=workspace, start=Mock(return_value=None), job_running=False, job_result=0)
            rule = {"source": "images", "folder": " trip", "action": "both"}
            result = run_scheduled_operations(app, background, rule, threading.Event(), Mock())
            self.assertEqual(result, 482)
            background.start.assert_called_once_with("tag", [" trip"], device="cpu")
            background.job_result = 1
            self.assertEqual(run_scheduled_operations(app, background, rule, threading.Event(), Mock()), 483)

    def test_failed_unmount_keeps_control_and_blocks_reopening(self):
        app = App()
        app.model_state = "ready"
        app.vault.path = Path("/dummy")
        rule = {"source": "vault", "action": "tag", "folder": ""}
        self.assertTrue(reserve_schedule(app, rule))
        with (patch("oubi_web.Vault") as private, patch("oubi_web.Workspace.encrypted"),
              patch("oubi_web.App"), patch("oubi_web.run_scheduled_operations", return_value=337)):
            private.return_value.close.side_effect = VaultError(170)
            self.assertEqual(execute_schedule(app, rule, "fixture", threading.Event(), Mock()), 344)
            self.assertEqual(private.return_value.close.call_count, 2)
            self.assertIs(app.vault.pending_close, private.return_value)
            release_schedule(app, rule)
            self.assertFalse(reserve_schedule(app, rule))
            self.assertIsNone(app.vault.app)
            self.assertFalse(app.vault.token)
            private.return_value.close.side_effect = None
            self.assertTrue(reserve_schedule(app, rule))
            self.assertIsNone(app.vault.pending_close)
            release_schedule(app, rule)

    def test_stale_manual_process_is_cleaned_before_reservation(self):
        app = App()
        app.model_state = "ready"
        rule = {"source": "vault", "action": "tag", "folder": ""}
        app.vault.process = Mock()
        app.vault.process.poll.return_value = 1
        app.vault.token = "stale"
        with patch.object(app.vault, "is_mounted", return_value=False):
            self.assertTrue(reserve_schedule(app, rule))
            self.assertIsNone(app.vault.process)
            self.assertFalse(app.vault.token)
            release_schedule(app, rule)

    def test_vault_waits_and_background_open_cannot_supply_a_browser_scope(self):
        app = App()
        app.model_state = "ready"
        rule = {"source": "vault", "folder": "trip", "action": "both"}
        app.vault.process = SimpleNamespace(poll=lambda: None)
        app.vault.token = "active"
        with patch.object(app.vault, "is_mounted", return_value=True):
            self.assertFalse(reserve_schedule(app, rule))
        app.vault.process = None
        app.vault.token = ""
        app.vault.path = Path("/crypt")
        self.assertTrue(reserve_schedule(app, rule))
        with (patch("oubi_web.Vault") as vault, patch("oubi_web.Workspace.encrypted"),
              patch("oubi_web.App") as background, patch("oubi_web.run_scheduled_operations", return_value=337)):
            background.return_value.duplicate_store = None
            progress = Mock()
            result = execute_schedule(app, rule, "password", threading.Event(), progress)
            self.assertEqual(result, 337)
            vault.return_value.unlock.assert_called_once_with("password")
            vault.return_value.close.assert_called_once_with()
            self.assertIsNone(app.vault.app)
            self.assertEqual(app.vault.scope, "")
            self.assertEqual([call.args[0]["stage"] for call in progress.call_args_list], [190, 25, 369])
        release_schedule(app, rule)
        self.assertIsNone(app.schedule_scope)
