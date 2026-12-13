#!/bin/bash
set -euo pipefail

apt-get -y update
apt-get -y upgrade
apt-get install -y bluetooth bluez python3 python3-venv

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
