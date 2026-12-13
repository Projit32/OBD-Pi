#!/bin/sh
set -eu

SERVICE_NAME="obd-dashboard"
APP_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
RUN_SCRIPT="${APP_DIR}/run.sh"
INIT_FILE="/etc/init.d/${SERVICE_NAME}"

if [ ! -f "${RUN_SCRIPT}" ]; then
    echo "Error: ${RUN_SCRIPT} not found. Place this script in the same directory as run.sh."
    exit 1
fi

chmod +x "${RUN_SCRIPT}"

XINIT_BIN="$(command -v xinit || echo /usr/bin/xinit)"

cat << EOF > "${INIT_FILE}"
#!/sbin/openrc-run

name="${SERVICE_NAME}"
description="OBD-II Dashboard (xinit ./run.sh)"

directory="${APP_DIR}"
command="${XINIT_BIN}"
command_args="${RUN_SCRIPT} -- vt1"
command_background="yes"
pidfile="/run/\${RC_SVCNAME}.pid"

# Log stdout and stderr for debugging
output_log="/var/log/${SERVICE_NAME}.log"
error_log="/var/log/${SERVICE_NAME}.err"

depend() {
    need localmount
    after bluetooth
}

start_post() {
    i=1
    while [ "\$i" -le 20 ]; do
        if DISPLAY=:0 xset -q >/dev/null 2>&1; then
            DISPLAY=:0 xset s off -dpms s noblank
            break
        fi
        sleep 0.5
        i=\$((i + 1))
    done
}
EOF

chmod +x "${INIT_FILE}"
rc-update add "${SERVICE_NAME}" default

echo "Installed and enabled OpenRC service: ${INIT_FILE}"
echo "  WorkingDirectory: ${APP_DIR}"
echo "  Start now with: rc-service ${SERVICE_NAME} start"
