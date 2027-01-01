"""Standard-library-only tests, using temporary dummy state, never live files."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from json_storage import JsonStorageError, load_object, load_team_roster, write_object


class JsonStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "team_data.json"
        self.teams = ["NERFD", "N3RFD"]

    def assert_no_temp(self):
        self.assertEqual(list(self.root.glob(".*.json.*.tmp")), [])

    def test_missing_files_initialize_without_writing(self):
        self.assertEqual(load_object(self.path, {}), {})
        self.assertEqual(load_team_roster(self.path, self.teams), {"NERFD": [], "N3RFD": []})
        self.assertFalse(self.path.exists())

    def test_all_three_files_round_trip(self):
        fixtures = {
            "team_data.json": {
                "NERFD": [{"username": "Dummyツ", "discord_id": 1, "team": "NERFD",
                           "discord_name": "Dummy"}],
                "N3RFD": [],
            },
            "applications.json": {"2": {"applicant_id": 1, "resolved": False}},
            "roster_messages.json": {"NERFD": [2, 3], "N3RFD": 4},
        }
        for filename, state in fixtures.items():
            with self.subTest(filename=filename):
                path = self.root / filename
                write_object(path, state)
                self.assertEqual(load_object(path, {}), state)
                new = {**state, "extra": {}}
                write_object(path, new)
                self.assertEqual(json.loads(path.read_text()), new)
                self.assert_no_temp()

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_permissions(self):
        write_object(self.path, {"old": True})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.path.chmod(0o640)
        write_object(self.path, {"new": True})
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)

    def test_partial_serialization_failure_preserves_existing_bytes(self):
        original = b'{"previous": true}'
        self.path.write_bytes(original)
        with self.assertRaises(TypeError):
            write_object(self.path, {"valid": [1], "invalid": object()})
        self.assertEqual(self.path.read_bytes(), original)
        self.assert_no_temp()

    def test_invalid_floating_point_does_not_replace_state(self):
        self.path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            write_object(self.path, {"invalid": float("nan")})
        self.assertEqual(self.path.read_bytes(), b'{}')
        self.assert_no_temp()

    def test_fsync_failure_before_replace_preserves_existing_bytes(self):
        self.path.write_bytes(b'{"old": true}')
        with patch("json_storage.os.fsync", side_effect=OSError("simulated disk failure")):
            with self.assertRaises(OSError):
                write_object(self.path, {"new": True})
        self.assertEqual(self.path.read_bytes(), b'{"old": true}')
        self.assert_no_temp()

    def test_replace_failure_preserves_existing_bytes(self):
        self.path.write_bytes(b'{"old": true}')
        with patch("json_storage.os.replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                write_object(self.path, {"new": True})
        self.assertEqual(self.path.read_bytes(), b'{"old": true}')
        self.assert_no_temp()

    def test_complete_replacement_not_truncation(self):
        self.path.write_bytes(b'{"old": true}')
        actual_replace = os.replace

        def check_replace(src, dest):
            self.assertEqual(self.path.read_bytes(), b'{"old": true}')
            self.assertEqual(json.loads(Path(src).read_text()), {"new": True})
            actual_replace(src, dest)

        with patch("json_storage.os.replace", side_effect=check_replace):
            write_object(self.path, {"new": True})
        self.assertEqual(load_object(self.path, {}), {"new": True})
        self.assert_no_temp()

    def test_invalid_existing_files_fail_closed(self):
        for name in ("team_data.json", "applications.json", "roster_messages.json"):
            for raw in (b'', b'  ', b'{"broken":', b'[]', b'null', b'\xff'):
                with self.subTest(name=name, raw=raw):
                    path = self.root / name
                    path.write_bytes(raw)
                    with self.assertRaises(JsonStorageError):
                        load_object(path, {})
                    self.assertEqual(path.read_bytes(), raw)

    def test_old_optional_fields_are_migrated_without_writing(self):
        raw = b'{"NERFD": [{"username": "Dummy", "discord_id": 1}], "N3RFD": []}'
        self.path.write_bytes(raw)
        roster = load_team_roster(self.path, self.teams)
        self.assertEqual(roster["NERFD"][0]["team"], "NERFD")
        self.assertEqual(roster["NERFD"][0]["discord_name"], "Unknown#0000")
        self.assertEqual(self.path.read_bytes(), raw)

    def test_bad_roster_shape_or_entries_are_not_discarded(self):
        for value in ({"NERFD": []}, {"NERFD": {}, "N3RFD": []},
                      {"NERFD": [None], "N3RFD": []},
                      {"NERFD": [{"username": "Dummy"}], "N3RFD": []}):
            with self.subTest(value=value):
                write_object(self.path, value)
                original = self.path.read_bytes()
                with self.assertRaises(JsonStorageError):
                    load_team_roster(self.path, self.teams)
                self.assertEqual(self.path.read_bytes(), original)

    @unittest.skipUnless(os.name == "posix", "directory sync on POSIX")
    def test_directory_sync_failure_after_replace_reports_committed_state(self):
        self.path.write_bytes(b'{}')
        real_fsync = os.fsync

        def fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("simulated directory fsync failure")
            real_fsync(fd)

        with patch("json_storage.os.fsync", side_effect=fsync):
            with self.assertLogs(level="WARNING"):
                write_object(self.path, {"new": True})
        self.assertEqual(load_object(self.path, {}), {"new": True})
        self.assert_no_temp()


if __name__ == "__main__":
    unittest.main()
