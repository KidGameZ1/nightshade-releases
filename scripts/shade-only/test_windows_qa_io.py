import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import export_locks
import verify


def winerror(code):
    error = OSError("simulated native sharing failure")
    error.winerror = code
    return error


class WindowsQaIoTests(unittest.TestCase):
    def test_reply_preserves_old_message_until_atomic_commit_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            response = root / "response.json"
            response.write_text('{"sequence":1,"locked":true}')
            original = export_locks.os.replace
            attempts = []
            def replace(source, destination):
                attempts.append(1)
                if len(attempts) == 1:
                    self.assertEqual(json.loads(response.read_text())["sequence"], 1)
                    raise winerror(5)
                original(source, destination)
            with patch.object(export_locks.os, "replace", side_effect=replace), patch.object(export_locks.time, "sleep"):
                export_locks.ExportLocks(root, root).reply(2, False)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(json.loads(response.read_text()), dict(sequence=2, locked=False, error=""))
            self.assertFalse((root / "response.tmp").exists())

    def test_cleanup_recovers_from_partially_deleted_directory_and_keeps_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); work = root / "work"; work.mkdir()
            (work / "host-report.json").write_text('{"passed":true}')
            (work / "scratch").write_text("temporary")
            original = verify.shutil.rmtree
            attempts = []
            def remove(path, *args, **kwargs):
                attempts.append(1)
                if len(attempts) == 1:
                    (work / "scratch").unlink()
                    raise winerror(145)
                return original(path, *args, **kwargs)
            with patch.object(verify.shutil, "rmtree", side_effect=remove), patch.object(export_locks.time, "sleep"):
                verify.retain_completed_check(work, root / "evidence")
            self.assertFalse(work.exists())
            self.assertEqual(len(attempts), 2)
            self.assertTrue(json.loads((root / "evidence/work/host-report.json").read_text())["passed"])

    def test_sharing_violation_is_retried(self):
        attempts = []
        def operation():
            attempts.append(1)
            if len(attempts) < 3:
                raise winerror(32)
            return "committed"
        with patch.object(export_locks.time, "sleep"):
            self.assertEqual(export_locks.retry_windows_io(operation), "committed")
        self.assertEqual(len(attempts), 3)

    def test_permanent_error_remains_visible_at_deadline(self):
        error = winerror(5)
        with patch.object(export_locks.time, "monotonic", side_effect=[0, .1, 2.1]), patch.object(export_locks.time, "sleep") as sleep:
            with self.assertRaises(OSError) as failure:
                export_locks.retry_windows_io(lambda: (_ for _ in ()).throw(error))
        self.assertIs(failure.exception, error)
        sleep.assert_called_once()

    def test_unrelated_io_error_is_not_retried(self):
        error = OSError("bad path")
        with patch.object(export_locks.time, "sleep") as sleep:
            with self.assertRaises(OSError) as failure:
                export_locks.retry_windows_io(lambda: (_ for _ in ()).throw(error))
        self.assertIs(failure.exception, error)
        sleep.assert_not_called()
