#!/bin/sh
set -euo pipefail

apk update
apk upgrade
apk add --no-cache bluez python3 py3-pip font-dejavu

git clone https://github.com/Projit32/OBD-Pi.git obd-pi
cd obd-pi
WORK_DIR=$(pwd)
echo $WORK_DIR
python3 -m venv $WORK_DIR/obd-env
source $WORK_DIR/obd-env/bin/activate
pip install -r ./requirements.txt
touch config.env
echo "export WORK_DIR=$WORK_DIR" >> config.env
cd ../
chmod -R 775 obd-pi/

rc-service dbus start && rc-update add dbus default
rc-service bluetooth start && rc-update add bluetooth default