#!/bin/sh
set -eu

FB_DEVICE="${1:-/dev/fb1}"

echo "=== Alpine Linux + GPIO Display Setup ==="

# Ensure community repository is enabled (required for xorg-server, openbox, etc.)
sed -i '/community/s/^#//' /etc/apk/repositories

# 1. Install minimal X11, Openbox, and Tkinter packages
echo "[1/3] Installing minimal GUI packages..."
apk update
apk add --no-cache \
  xorg-server \
  xf86-video-fbdev \
  xf86-input-libinput \
  eudev \
  xinit \
  openbox \
  python3-tkinter \
  xrandr \
  xset \
  xsetroot \
  xhost

# Set up udev so Xorg can detect touchscreen/input devices
setup-devd udev

# Allow non-root users to launch Xorg if needed
mkdir -p /etc/X11
printf "allowed_users=anybody\nneeds_root_rights=yes\n" > /etc/X11/Xwrapper.config

# 2. Configure X11 to use the GPIO display framebuffer
echo "[2/3] Configuring X11 for ${FB_DEVICE}..."
mkdir -p /etc/X11/xorg.conf.d
cat <<EOF > /etc/X11/xorg.conf.d/99-fbdev.conf
Section "Device"
    Identifier "LCD"
    Driver "fbdev"
    Option "fbdev" "${FB_DEVICE}"
EndSection

Section "Screen"
    Identifier "LCDScreen"
    Device "LCD"
    Monitor "LCDMonitor"
EndSection

Section "Monitor"
    Identifier "LCDMonitor"
EndSection
EOF

# 3. Build and run touchscreen calibrator
echo "[3/3] Calibrating display..."
apk add --no-cache git g++ make libx11-dev libxi-dev xorgproto libxrandr-dev
git clone https://github.com/kreijack/xlibinput_calibrator.git
cd xlibinput_calibrator/src
make
xinit ./xlibinput_calibrator --show-x11-config

echo ""
echo "Setup complete."
if [ ! -e "${FB_DEVICE}" ]; then
  echo "WARNING: ${FB_DEVICE} does not exist yet. Check your usercfg.txt overlay and reboot before running startx."
else
  echo "Detected ${FB_DEVICE}. Run 'startx' to launch your Tkinter app."
fi
