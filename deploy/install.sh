#!/bin/bash
set -euo pipefail
cd /opt/myai
id myai >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin myai
install -d -o myai -g myai -m 700 /var/lib/myai /var/backups/myai
test -s private/bge/model_quantized.onnx && test -s private/bge/tokenizer.json || { echo "Missing BGE model"; exit 1; }
python3 -m venv .venv
.venv/bin/pip install --only-binary=:all: -r requirements-cloud.txt
for key in web bridge; do
 if ! test -s "/var/lib/myai/$key.key"; then
   (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(36))' > "/var/lib/myai/$key.key")
 fi
 chown myai:myai "/var/lib/myai/$key.key"
done
install -m 644 deploy/myai.service deploy/myai-backup.service deploy/myai-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable myai.service
systemctl restart myai.service
systemctl enable --now myai-backup.timer
for i in $(seq 1 30); do curl -fsS http://127.0.0.1:8788/ >/dev/null && exit 0; sleep 1; done
exit 1
