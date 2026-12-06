"""Prevent accidental edits of the original strategy scripts and MIT notice."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class UpstreamPreservation(unittest.TestCase):
    def test_original_python_tools_and_license_are_byte_identical(self):
        manifest = json.loads((ROOT / 'docs/UPSTREAM_HASHES.json').read_text())
        self.assertEqual(len(manifest['files']), 12)
        for name, expected in manifest['files'].items():
            with self.subTest(file=name):
                self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), expected)
