"""Minimal container liveness checks without account data or credentials."""
import json
import os
from pathlib import Path
import sys
import time
import urllib.request


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else 'app'
    if target == 'app':
        with urllib.request.urlopen('http://127.0.0.1:3000/api/health', timeout=4) as response:
            if response.status != 200:
                raise SystemExit(1)
        return
    if target == 'monitor':
        directory = Path(os.environ.get('DAYTRADER_DATA_DIR','/data'))
        path = directory / 'monitor-heartbeat.json'
        heartbeat = json.loads(path.read_text())
        timestamp = float(heartbeat['timestamp'])
        interval = int(os.environ.get('MONITOR_INTERVAL_SECONDS') or heartbeat.get('poll_seconds',300))
        if not 0 <= time.time() - timestamp <= max(120, 3 * interval):
            raise SystemExit(1)
        return
    if target == 'tr-sync':
        path = Path('/tr-data/tr-readonly.json')
        interval = int(os.environ.get('TR_SYNC_INTERVAL_SECONDS','300'))
        if not 0 <= time.time() - path.stat().st_mtime <= max(120, 3 * interval):
            raise SystemExit(1)
        return
    raise SystemExit('Unbekannter Healthcheck')


if __name__ == '__main__':
    main()
