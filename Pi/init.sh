#!/usr/bin/env bash
set -euo pipefail

FB_DEVICE="${1:-/dev/fb1}"

echo "=== Raspberry Pi Lite + GPIO Display Setup ==="

# 1. Install minimal X11, Openbox, and Tkinter packages
echo "[1/3] Installing minimal GUI packages..."
sudo apt update
sudo apt install -y --no-install-recommends \
  xserver-xorg \
  xserver-xorg-video-fbdev \
  xinit \
  openbox \
  python3-tk
sudo apt install -y --no-install-recommends xserver-xorg-legacy
echo -e "allowed_users=anybody\nneeds_root_rights=yes" | sudo tee /etc/X11/Xwrapper.config

# 2. Configure X11 to use the GPIO display framebuffer
echo "[2/3] Configuring X11 for ${FB_DEVICE}..."
sudo mkdir -p /etc/X11/xorg.conf.d
cat <<EOF | sudo tee /etc/X11/xorg.conf.d/99-fbdev.conf >/dev/null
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

## 3. Create ~/.xinitrc to launch the Tkinter app directly
echo "[3/3] Calibrating display"
sudo apt install -y git g++ make libx11-dev libxi-dev x11proto-dev libxrandr-dev
g++ gui_x11.cc -lX11 -lXrandr -o gui_x11
git clone https://github.com/kreijack/xlibinput_calibrator.git
cd xlibinput_calibrator/src
make
xinit ./xlibinput_calibrator --show-x11-config

echo ""
echo "Setup complete."
if [ ! -e "${FB_DEVICE}" ]; then
  echo "WARNING: ${FB_DEVICE} does not exist yet. Install your 3.5-inch LCD driver and reboot before running startx."
else
  echo "Detected ${FB_DEVICE}. Run 'startx' to launch your Tkinter app."
fi