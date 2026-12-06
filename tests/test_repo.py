"""Packaging and execution-contract checks for the OpenAI/Codex adaptation."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from _load import ROOT

SKILLS = ["trader-scanner", "trader-news", "trader-entry", "trader-exit", "trader-timemachine",
          "trader-risk", "trader-budget", "trader-broker", "trader-alerts", "trader-analyst",
          "trader-pelosi"]


def frontmatter(path):
    text = Path(path).read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return match.group(1) if match else "", text


class Repo(unittest.TestCase):
    def test_eleven_portable_skill_folders(self):
        found = sorted(p.parent.name for p in Path(ROOT).glob("trader-*/SKILL.md"))
        self.assertEqual(found, sorted(SKILLS))
        for name in SKILLS:
            fm, text = frontmatter(Path(ROOT) / name / "SKILL.md")
            self.assertIn("name: " + name, fm)
            self.assertIn("description:", fm)
            self.assertGreater(len(text.splitlines()), 60)
            self.assertNotIn("CLAUDE_SKILL_DIR", text)
            self.assertIn("${SKILL_DIR}", text)
            self.assertIn("OpenAI und Codex", text)
            self.assertIn("not financial advice", text)
            self.assertIn("Ausschließlich Paper Trading und Ordervorschläge zur manuellen Ausführung", text)
            self.assertIn("Niemals Broker-Ordertools aufrufen", text)
            self.assertIn("ISIN", text)
            self.assertIn("Spread", text)
            self.assertIn("USD", text)
            self.assertIn("America/New_York", text)

    def test_original_license_and_reference_documents_retained(self):
        license_text = (Path(ROOT) / "LICENSE").read_text()
        self.assertTrue(license_text.startswith("MIT License\n"))
        self.assertIn("Copyright (c) 2026 Jake Schincariol", license_text)
        self.assertTrue((Path(ROOT) / "docs/UPSTREAM_README.md").is_file())
        for name in SKILLS:
            self.assertTrue((Path(ROOT) / "docs/upstream-skills" / name / "SKILL.md").is_file())

    def test_legacy_manifest_remains_optional_and_paper_only(self):
        plugin = json.loads((Path(ROOT) / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(plugin["name"], "day-trader-skill")
        self.assertEqual(plugin["skills"], "./")
        self.assertEqual(plugin["license"], "MIT")
        self.assertIn("manual order proposals only", plugin["description"])
        market = json.loads((Path(ROOT) / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(market["plugins"][0]["name"], "day-trader-skill")

    def test_original_tools_remain_python_3_8_compatible(self):
        import ast
        for name in SKILLS:
            scripts = list((Path(ROOT) / name).glob("*.py"))
            self.assertTrue(scripts)
            for script in scripts:
                # This syntax check complements the offline strategy suites.
                ast.parse(script.read_text(), filename=str(script), feature_version=(3, 8))

    def test_original_example_keeps_conservative_limits(self):
        cfg = json.loads((Path(ROOT) / "trader-budget/config.example.json").read_text())
        for key in ("max_loss_per_trade_usd", "max_daily_loss_usd", "max_trades_per_day",
                    "min_reward_risk", "require_stop", "no_entries_after", "flat_by"):
            self.assertIn(key, cfg)
        self.assertIs(cfg["require_stop"], True)
        self.assertIs(cfg["paper"], True)
        for key in ("allow_short", "allow_margin", "allow_options"):
            self.assertIs(cfg.get(key, False), False)


class Install(unittest.TestCase):
    def run_installer(self, *args):
        return subprocess.run([sys.executable, str(Path(ROOT) / "scripts/install_skills.py")] + list(args),
                              capture_output=True, text=True, timeout=30)

    def test_complete_project_install_is_independent_of_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_installer("--project", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            dest = Path(tmp) / ".agents/skills"
            self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted(SKILLS))
            for name in SKILLS:
                self.assertEqual((dest / name / "SKILL.md").read_bytes(),
                                 (Path(ROOT) / name / "SKILL.md").read_bytes())
                for source in (Path(ROOT) / name).glob("*.py"):
                    self.assertEqual(source.read_bytes(), (dest / name / source.name).read_bytes())
            self.assertFalse((dest / "trader-broker/claude_desktop_config.example.json").exists())
            # A copied script runs without access to its original folder.
            help_result = subprocess.run([sys.executable, str(dest / "trader-entry/entry.py"), "--help"],
                                         capture_output=True, text=True, timeout=10)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)

    def test_refuses_overwrite_and_force_keeps_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "skills"
            self.assertEqual(self.run_installer("--destination", str(dest)).returncode, 0)
            custom = dest / "trader-entry/local-note.txt"
            custom.write_text("user edit")
            refused = self.run_installer("--destination", str(dest))
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(custom.read_text(), "user edit")
            forced = self.run_installer("--destination", str(dest), "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            backups = list(Path(tmp).glob("day-trader-backup-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / "trader-entry/local-note.txt").read_text(), "user edit")
            self.assertFalse(custom.exists())

    def test_refuses_source_as_destination(self):
        result = self.run_installer("--destination", ROOT, "--force")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Quelle darf nicht Installationsziel", result.stderr)

    def test_refuses_destination_inside_a_source_skill(self):
        destination = str(Path(ROOT) / "trader-entry/accidental-install")
        result = self.run_installer("--destination", destination)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("innerhalb eines Quell-Skills", result.stderr)
        self.assertFalse(Path(destination).exists())

    def test_refuses_target_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "skills"
            dest.mkdir()
            (dest / "trader-entry").symlink_to(Path(ROOT) / "trader-entry", target_is_directory=True)
            result = self.run_installer("--destination", str(dest), "--force")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Symlink", result.stderr)


if __name__ == "__main__":
    unittest.main()
