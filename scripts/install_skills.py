#!/usr/bin/env python3
"""Install the eleven self-contained Codex skills without third-party packages."""
import argparse
import datetime
import shutil
import sys
import tempfile
from pathlib import Path

SKILLS = (
    "trader-scanner", "trader-news", "trader-entry", "trader-exit",
    "trader-timemachine", "trader-risk", "trader-budget", "trader-broker",
    "trader-alerts", "trader-analyst", "trader-pelosi",
)
ROOT = Path(__file__).resolve().parents[1]


def install(destination, force=False):
    destination = Path(destination).expanduser().absolute()
    for skill in SKILLS:
        source = (ROOT / skill).resolve()
        if source == destination.resolve() or source in destination.resolve().parents:
            raise ValueError("Installationsziel darf nicht innerhalb eines Quell-Skills liegen: %s" % destination)
        if not (ROOT / skill / "SKILL.md").is_file():
            raise ValueError("Quelldatei fehlt: %s/SKILL.md" % skill)
        target = destination / skill
        if target.is_symlink():
            raise ValueError("Symlink wird nicht überschrieben: %s" % target)
        if target.exists() and not force:
            raise ValueError("Bereits vorhanden: %s; --force erstellt zuerst ein Backup" % target)
        if target.resolve() == (ROOT / skill).resolve():
            raise ValueError("Quelle darf nicht Installationsziel sein: %s" % target)
    destination.mkdir(parents=True, exist_ok=True)
    backup = None
    with tempfile.TemporaryDirectory(prefix=".day-trader-stage-", dir=str(destination.parent)) as stage:
        stage = Path(stage)
        for skill in SKILLS:
            shutil.copytree(ROOT / skill, stage / skill, ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "claude_desktop_config.example.json"))
        existing = [s for s in SKILLS if (destination / s).exists()]
        if existing:
            backup = Path(tempfile.mkdtemp(
                prefix="day-trader-backup-%s-" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                dir=str(destination.parent)))
            for skill in existing:
                shutil.copytree(destination / skill, backup / skill)
        changed = []
        try:
            for skill in SKILLS:
                target = destination / skill
                if target.exists():
                    shutil.rmtree(target)
                changed.append(skill)
                shutil.move(str(stage / skill), str(target))
        except Exception:
            for skill in changed:
                target = destination / skill
                if target.exists():
                    shutil.rmtree(target)
                if backup and (backup / skill).exists():
                    shutil.copytree(backup / skill, target)
            raise
    return destination, backup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--project", metavar="PATH", help="Projektinstallation unter PATH/.agents/skills")
    target.add_argument("--destination", metavar="PATH", help="Eigener Skill-Ordner")
    parser.add_argument("--force", action="store_true", help="Bestehende Skills nach Backup ersetzen")
    args = parser.parse_args(argv)
    destination = (Path(args.project).expanduser() / ".agents" / "skills" if args.project
                   else Path(args.destination).expanduser() if args.destination
                   else Path.home() / ".agents" / "skills")
    try:
        installed, backup = install(destination, args.force)
    except (ValueError, OSError) as exc:
        print("Installation fehlgeschlagen: %s" % exc, file=sys.stderr)
        return 1
    print("11 Skills installiert: %s" % installed)
    if backup:
        print("Backup: %s" % backup)
    print("Codex neu starten; beispielsweise $trader-scanner verwenden.")
    print("Ausschließlich Paper Trading und manuelle Ordervorschläge.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
