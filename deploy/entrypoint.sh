#!/bin/sh
set -eu
umask 077
TASK_DATA_DIR=${DAYTRADER_DATA_DIR:-/data}
TASK_MODE=${DAYTRADER_MODE:-production}
TASK_COMMAND=${1:-server}
if [ "$#" -gt 0 ]; then shift; fi
case "$TASK_COMMAND" in
  server)
    case "$TASK_MODE" in
      demo) TASK_MODE_FLAG=--demo ;;
      production) TASK_MODE_FLAG=--production ;;
      *) printf '%s\n' 'DAYTRADER_MODE muss demo oder production sein.' >&2; exit 2 ;;
    esac
    if [ -z "${PUBLIC_ORIGIN:-}" ]; then
      printf '%s\n' 'PUBLIC_ORIGIN=https://deine-domain ist für den Container erforderlich.' >&2
      exit 2
    fi
    exec python -m daytrader.server "$TASK_MODE_FLAG" --data-dir "$TASK_DATA_DIR" \
      --host 0.0.0.0 --port 3000 --require-auth --public-origin "$PUBLIC_ORIGIN" "$@"
    ;;
  monitor)
    case "$TASK_MODE" in
      production) TASK_NETWORK_FLAG=--allow-network ;;
      demo) TASK_NETWORK_FLAG=--offline ;;
      *) printf '%s\n' 'DAYTRADER_MODE muss demo oder production sein.' >&2; exit 2 ;;
    esac
    if [ -n "${MONITOR_INTERVAL_SECONDS:-}" ]; then
      set -- --interval "$MONITOR_INTERVAL_SECONDS" "$@"
    fi
    exec python -m daytrader.monitor --data-dir "$TASK_DATA_DIR" "$TASK_NETWORK_FLAG" "$@"
    ;;
  tr-sync)
    if [ "${TR_CONFIRM_EUR:-false}" != true ]; then
      printf '%s\n' 'Trade-Republic-Sync benötigt ausdrücklich TR_CONFIRM_EUR=true nach Prüfung der Kontowährung.' >&2
      exit 2
    fi
    exec python -m daytrader.tr_sync --session-file /run/secrets/tr_session \
      --account-file /run/secrets/tr_account --output /tr-data/tr-readonly.json \
      --interval "${TR_SYNC_INTERVAL_SECONDS:-300}" --confirm-eur "$@"
    ;;
  *) exec "$TASK_COMMAND" "$@" ;;
esac
