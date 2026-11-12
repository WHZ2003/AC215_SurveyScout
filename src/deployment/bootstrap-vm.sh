#!/bin/bash
# Bootstrap only the dedicated SurveyScout VM and its newly attached data disk.
set -euo pipefail
if mountpoint -q /srv/surveyscout && test -f /srv/surveyscout/bootstrap-complete; then
    exit 0
fi
exec > >(tee -a /var/log/surveyscout-bootstrap.log) 2>&1
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl gnupg git jq python3
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian bookworm stable' > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
device=/dev/disk/by-id/google-surveyscout-data
test -b "$device"
if ! blkid "$device"; then
    # This script is attached only to the new dedicated data disk created by provisioning.
    mkfs.ext4 -L surveyscout-data "$device"
fi
mkdir -p /srv/surveyscout
disk_uuid=$(blkid -s UUID -o value "$device")
grep -q "$disk_uuid" /etc/fstab || echo "UUID=$disk_uuid /srv/surveyscout ext4 defaults,nofail 0 2" >> /etc/fstab
mountpoint -q /srv/surveyscout || mount /srv/surveyscout
systemctl stop docker.service docker.socket
mkdir -p /srv/surveyscout/docker /etc/docker
printf '%s\n' '{"data-root":"/srv/surveyscout/docker","log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}' > /etc/docker/daemon.json
systemctl enable --now docker
mkdir -p /srv/surveyscout/app /srv/surveyscout/backups
touch /srv/surveyscout/bootstrap-complete
echo 'SURVEYSCOUT_BOOTSTRAP_COMPLETE'
