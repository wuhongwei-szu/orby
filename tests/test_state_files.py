"""File publication tests using isolated state and no platform access."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))

import common
import local_state


class StateFiles(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'nested' / 'state.json'

    def test_concurrent_writers_do_not_share_a_temporary_name(self):
        ready = threading.Barrier(2, timeout=10)
        original_sync = os.fsync
        original_replace = os.replace
        observed = []

        def sync(descriptor):
            original_sync(descriptor)
            ready.wait()

        def publish(source, target):
            observed.append(Path(source))
            original_replace(source, target)

        payloads = [{'index': index, 'content': str(index) * 4096} for index in range(2)]
        with (patch.object(local_state.os, 'fsync', side_effect=sync),
              patch.object(local_state.os, 'replace', side_effect=publish),
              ThreadPoolExecutor(2) as pool):
            writes = [pool.submit(common.save_json_atomic, self.path, data) for data in payloads]
            for write in writes:
                write.result()
        self.assertEqual(len(set(observed)), 2)
        self.assertEqual({name.parent for name in observed}, {self.path.parent})
        self.assertIn(local_state.read_json(self.path, None), payloads)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failed_encoding_leaves_no_partial_file(self):
        common.save_json_atomic(self.path, {'before': 9})
        original = self.path.read_bytes()
        with self.assertRaises(TypeError):
            common.save_json_atomic(self.path, {'after': object()})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_fsync_or_replace_failure_leaves_latest_committed_bytes(self):
        common.save_json_atomic(self.path, {'day': 1})
        for operation in ('fsync', 'replace'):
            with self.subTest(operation=operation), patch.object(local_state.os, operation, side_effect=OSError):
                with self.assertRaises(OSError):
                    common.save_json_atomic(self.path, {'day': 2})
                self.assertEqual(local_state.read_json(self.path, None), {'day': 1})
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_capture_sorting_and_common_indentation_are_preserved(self):
        data = {'z': '示例', 'a': 2}
        local_state.write_json_atomic(self.path, data, indent=None, sort_keys=True)
        self.assertEqual(self.path.read_text(encoding='utf-8'), json.dumps(data, ensure_ascii=False, sort_keys=True))
        common.save_json_atomic(self.path, data)
        self.assertEqual(self.path.read_text(encoding='utf-8'), json.dumps(data, ensure_ascii=False, indent=2))

    def test_relative_filename_can_be_written_without_a_parent_argument(self):
        previous = Path.cwd()
        try:
            os.chdir(self.path.parent.parent)
            common.save_json_atomic('state.json', {'counter': 1})
            self.assertEqual(local_state.read_json('state.json', None), {'counter': 1})
        finally:
            os.chdir(previous)


if __name__ == '__main__':
    unittest.main()
