#!/usr/bin/env bash
set -euo pipefail
umask 077
release=${1:?Absolute release directory required}
[[ "$release" =~ ^/opt/quant-paper/releases/[0-9]{8}-[0-9]{6}$ ]] || { echo 'Invalid release directory'; exit 2; }
[[ $(id -u) = 0 ]] || { echo 'Bootstrap requires root'; exit 2; }
[[ -f "$release/pyproject.toml" && -d "$release/src" ]] || exit 2
if systemctl is-active --quiet quant-paper.service; then
    echo 'Existing PAPER service is running; inspect account and stop explicitly before an upgrade.'
    exit 2
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends python3-venv ca-certificates logrotate
if ! getent passwd quant-paper >/dev/null; then
    useradd --system --home-dir /var/lib/quant-paper --shell /usr/sbin/nologin quant-paper
fi
install -d -m 0755 /opt/quant-paper
install -d -m 0700 -o quant-paper -g quant-paper /var/lib/quant-paper /var/lib/quant-paper/home /var/lib/quant-paper/archive /var/cache/quant-paper
if [[ ! -x /opt/quant-paper/venv/bin/python ]]; then
    python3 -m venv /opt/quant-paper/venv
fi
/opt/quant-paper/venv/bin/python -m pip install --upgrade pip
/opt/quant-paper/venv/bin/python -m pip install -c "$release/deploy/quant/constraints.txt" -e "$release[server,bitget]" 'vnpy_sqlite==1.1.3' 'pyarrow>=19,<26'
/opt/quant-paper/venv/bin/python -m pip check
chgrp -R quant-paper /opt/quant-paper/venv
chmod -R g+rX /opt/quant-paper/venv
if [[ -e /opt/quant-paper/current && ! -L /opt/quant-paper/current ]]; then
    echo 'Refusing to replace a non-symlink current path'; exit 2
fi
chmod -R a+rX "$release"
ln -sfn "$release" /opt/quant-paper/current
install -m 0644 "$release/deploy/quant/quant-paper.service" /etc/systemd/system/quant-paper.service
install -m 0644 "$release/deploy/quant/logrotate.conf" /etc/logrotate.d/quant-paper
systemd-analyze verify /etc/systemd/system/quant-paper.service
systemctl daemon-reload
systemctl enable quant-paper.service
echo 'INSTALL_COMPLETE; service installed, not started until source/import verification'
