#!/usr/bin/env bash
# Provision a Google Compute Engine VM to run JobHunter 24/7 via Docker Compose.
#
# Usage:
#   export GCP_PROJECT_ID="your-gcp-project-id"
#   export GCP_ZONE="us-central1-a"        # us-central1, us-west1, or us-east1 qualify for Always Free e2-micro
#   export MACHINE_TYPE="e2-small"         # Use "e2-micro" for $0 Always Free tier (adds 2GB swap automatically)
#   bash deploy/gcp/setup_gce_vm.sh

set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID first}"
ZONE="${GCP_ZONE:-us-central1-a}"
VM_NAME="${GCP_VM_NAME:-jobhunter-vm}"
MACHINE_TYPE="${MACHINE_TYPE:-e2-small}"
DISK_SIZE="${DISK_SIZE:-30GB}"

echo "==> Creating Compute Engine VM '${VM_NAME}' (${MACHINE_TYPE}) in ${PROJECT_ID}/${ZONE}..."

gcloud compute instances create "${VM_NAME}" \
  --project="${PROJECT_ID}" \
  --zone="${ZONE}" \
  --machine-type="${MACHINE_TYPE}" \
  --boot-disk-size="${DISK_SIZE}" \
  --boot-disk-type="pd-standard" \
  --image-family="ubuntu-2404-lts-amd64" \
  --image-project="ubuntu-os-cloud" \
  --metadata=startup-script='#!/bin/bash
set -e
# Add 2GB swap so Chromium + LibreOffice run smoothly even on e2-micro
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo "/swapfile none swap sw 0 0" >> /etc/fstab
fi

# Install Docker & Docker Compose plugin
if ! command -v docker >/dev/null 2>&1; then
  apt-get update
  apt-get install -y ca-certificates curl gnupg git
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
'

echo ""
echo "==> VM created. Next steps:"
echo "1. Copy your local repo, .env, secrets/credentials.json, secrets/token.json, and data/browser_profile:"
echo "   gcloud compute scp --recurse --zone=${ZONE} . ${VM_NAME}:~/JobHunter"
echo "2. SSH into the VM and start the daemon:"
echo "   gcloud compute ssh --zone=${ZONE} ${VM_NAME} --command='cd ~/JobHunter && sudo docker compose up -d --build'"
echo "3. Tail live logs:"
echo "   gcloud compute ssh --zone=${ZONE} ${VM_NAME} --command='cd ~/JobHunter && sudo docker compose logs -f'"
