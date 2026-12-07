#!/usr/bin/env bash
# Initializes empty credential placeholders only. It never reads a credential.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
if [[ ${EUID} -ne 0 ]]; then
  printf '%s\n' 'Für rootful Docker auf dem VPS: sudo bash deploy/bootstrap.sh' >&2
  exit 1
fi
install -d -m 0700 secrets backups
for TASK_SECRET in openai_api_key tr_session tr_account; do
  if [[ ! -e secrets/$TASK_SECRET ]]; then
    install -m 0400 /dev/null "secrets/$TASK_SECRET"
  fi
  # Docker Compose file secrets are bind mounts; uid/mode declarations alone
  # do not change host ownership. Match the container's unprivileged UID.
  chown 10001:10001 "secrets/$TASK_SECRET"
  chmod 0400 "secrets/$TASK_SECRET"
done
printf '%s\n' 'Leere Secret-Dateien angelegt. KI und Trade-Republic-Sync bleiben optional.'
