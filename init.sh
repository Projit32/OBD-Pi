#!/bin/bash
set -euo pipefail

apt-get -y update
apt-get -y upgrade
apt-get install -y bluetooth bluez

git clone https://github.com/Projit32/OBD-Pi.git obd-pi
cd obd-pi
WORK_DIR=$(pwd)
echo $WORK_DIR
python -m venv $WORK_DIR/obd-env
source $WORK_DIR/obd-env/bin/activate
pip install -r ./requirements.txt
touch config.env
echo "export WORK_DIR=$WORK_DIR" >> config.env
cd ../
chmod -R 775 obd-pi/

SERVICE_NAME="obd-dashboard"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_SCRIPT="${APP_DIR}/run.sh"
USER_SYSTEMD_DIR="/etc/systemd/system/"
SERVICE_FILE="${USER_SYSTEMD_DIR}/${SERVICE_NAME}.service"

if [[ ! -f "${RUN_SCRIPT}" ]]; then
    echo "Error: ${RUN_SCRIPT} not found. Place this script in the same directory as run.sh."
    exit 1
fi

chmod +x "${RUN_SCRIPT}"
mkdir -p "${USER_SYSTEMD_DIR}"

XINIT_BIN="$(command -v xinit || echo /usr/bin/xinit)"

cat << EOF > "${SERVICE_FILE}"
[Unit]
Description=OBD-II Dashboard (xinit ./run.sh)
After=default.target bluetooth.target

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
ExecStart=${XINIT_BIN} ${RUN_SCRIPT}
ExecStartPost=/bin/bash -c 'for i in \$(seq 1 20); do DISPLAY=:0 xset -q >/dev/null 2>&1 && DISPLAY=:0 xset s off -dpms s noblank && break; sleep 0.5; done'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF


systemctl daemon-reload
systemctl enable "${SERVICE_NAME}.service"



echo "Installed and enabled user service: ${SERVICE_FILE}"
echo "  WorkingDirectory: ${APP_DIR}"
