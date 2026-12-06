#!/bin/bash

source config.env
rfkill unblock bluetooth
bluetoothctl -- power on
source $WORK_DIR/obd-env/bin/activate
rfcomm connect /dev/rfcomm0 $OBD_MAC_ID $OBD_CANNEL_ID &
rfcomm connect /dev/rfcomm0 00:10:CC:4F:36:03 1 & > /dev/null  sleep 2 && python obd-reader-test.py
sleep 2
python $WORK_DIR/app.py