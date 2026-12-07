"""Offline bridge to the unmodified upstream strategy tools. No broker access."""
import functools
import gzip
import importlib.util
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@functools.lru_cache(maxsize=3)
def _tool(folder, filename):
    spec = importlib.util.spec_from_file_location(filename, ROOT / folder / (filename + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def analyze(payload):
    """Replay a bundled historical USD session, never relabelled as EUR/live."""
    at = str(payload.get("at", "10:15"))
    if not re.fullmatch(r"(?:09|10):[0-5][0-9]", at):
        raise ValueError("Analysezeit muss zwischen 09:00 und 10:59 Uhr New York liegen.")
    setup = payload.get("setup", "orb")
    if setup not in ("orb", "level"):
        raise ValueError("Setup muss orb oder level sein.")
    level = float(payload.get("level", 365.5)) if setup == "level" else None
    if level is not None and (not math.isfinite(level) or level <= 0):
        raise ValueError("Kursniveau muss positiv und endlich sein.")
    stop_rule = payload.get("stop_rule", "or-mid")
    if stop_rule not in ("or-mid", "or-low"):
        raise ValueError("Stop-Regel muss or-mid oder or-low sein.")
    target_r = str(payload.get("target_r", "1"))
    if target_r not in ("1", "1.5", "2", "3"):
        raise ValueError("Ziel muss 1, 1.5, 2 oder 3 R sein.")
    entry = _tool("trader-entry", "entry")
    exit_tool = _tool("trader-exit", "exit")
    tm = _tool("trader-timemachine", "timemachine")
    chart = entry.parse_chart((ROOT / "tests/fixtures/trader-entry/TSLA-2026-10-19-5m.json").read_text(), "TSLA")
    now = entry.parse_now("2026-10-19 " + at)
    result = entry.evaluate(chart, now, setup=setup, level=level)
    result = {k: v for k, v in result.items() if not k.startswith("_")}
    out = {"source": "Mitgelieferte historische Testdaten; keine aktuellen Kurse",
           "currency": "USD", "date": "2026-10-19", "timezone": "America/New_York",
           "symbol": "TSLA", "entry": result, "plan": None, "simulation": None,
           "note": "Keine EUR-Umrechnung. Simulation ohne EU-Handelskosten; für Euro-Orders separates Paper-Modell verwenden."}
    if result.get("status") != "triggered":
        return out
    trigger = result["trigger"]
    orr = result["opening_range"]
    c = exit_tool.compute(trigger["price"], "or_mid" if stop_rule == "or-mid" else "or_low",
                          None, "r", exit_tool.D(target_r), orr["high"], orr["low"])
    plan = {"symbol": "TSLA", "side": "buy", "date": "2026-10-19", "setup": setup,
            "entry": float(c["entry"]), "stop": float(c["stop"]), "target": float(c["target"]),
            "entry_time": trigger["time"], "entry_bar": trigger["bar_index"], "interval": "5m",
            "opening_range": orr, "stop_rule": "or_mid" if stop_rule == "or-mid" else "or_low",
            "target_r": float(target_r), "flat_by": "15:55"}
    out["plan"] = plan
    # As-of gating in upstream excludes all current-session bars from the bootstrap pool.
    with gzip.open(ROOT / "tests/fixtures/trader-timemachine/TSLA-60d5m.json.gz", "rt") as handle:
        out["simulation"] = tm.time_machine(handle.read(), tm.normalize_plan(plan), now,
                                             replays=1000, seed=19, source="offline-fixture")
    return out
