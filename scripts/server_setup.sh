#!/usr/bin/env bash
# Review this file before running it as root on your own Ubuntu 24.04 VPS.
# Installs Docker from Docker's signed apt repository; no remote script execution.
set -euo pipefail
if [[ ${EUID} -ne 0 ]]; then
  printf '%s\n' 'Als root oder mit sudo bash scripts/server_setup.sh ausführen.' >&2
  exit 1
fi
. /etc/os-release
if [[ ${ID:-} != ubuntu || ${VERSION_ID:-} != 24.04 ]]; then
  printf '%s\n' 'Dieses Setup unterstützt ausschließlich Ubuntu 24.04 LTS.' >&2
  exit 1
fi
apt-get update
apt-get install -y ca-certificates curl gnupg git nano python3-venv
install -m 0755 -d /etc/apt/keyrings
TASK_KEY=$(mktemp)
trap 'rm -f "$TASK_KEY"' EXIT
curl --fail --show-error --silent --location https://download.docker.com/linux/ubuntu/gpg --output "$TASK_KEY"
TASK_FINGERPRINT=$(gpg --show-keys --with-colons "$TASK_KEY" | awk -F: '$1 == "fpr" {print $10; exit}')
if [[ "$TASK_FINGERPRINT" != 9DC858229FC7DD38854AE2D88D81803C0EBFCD88 ]]; then
  printf '%s\n' 'Docker-Signaturschlüssel passt nicht zum erwarteten Fingerabdruck. Abbruch.' >&2
  exit 1
fi
install -m 0644 "$TASK_KEY" /etc/apt/keyrings/docker.asc
TASK_ARCH=$(dpkg --print-architecture)
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $TASK_ARCH
Signed-By: /etc/apt/keyrings/docker.asc
EOF
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
printf '%s\n' 'Docker ist eingerichtet. Das Projekt wird separat mit docker compose gestartet.'
