#!/bin/bash
# Add Bluetooth for game controllers to a control Pi whose image has none.
# BlueZ 5.72 and libdw/libelf come from Ubuntu 24.04 (same C library as the
# image); the chip firmware from Raspberry Pi, pinned like in meta-raspberrypi.
# Usage: install.sh <control-pi> <password-file>
set -euo pipefail
HOST=$1 PASSWORD_FILE=$2
HERE="$(cd "$(dirname "$0")" && pwd)"
CONF="$HERE/../../yocto/recipes-connectivity/bluez5/files"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
FIRMWARE=https://raw.githubusercontent.com/RPi-Distro/bluez-firmware/78d6a07730e2d20c035899521ab67726dc028e1c/debian/firmware/broadcom/BCM4345C0.hcd
SHA=51c45e77ddad91a19e96dc8fb75295b2087c279940df2634b23baf71b6dea42c
mkdir -p "$WORK/root/usr/lib/firmware/brcm"
curl -fsSL -m 60 -o "$WORK/root/usr/lib/firmware/brcm/BCM4345C0.hcd" "$FIRMWARE"
echo "$SHA  $WORK/root/usr/lib/firmware/brcm/BCM4345C0.hcd" | shasum -a 256 -c -
mkdir "$WORK/deb"
cat > "$WORK/deb/SUMS" <<SUMS
88fbffa6ef5a816704240d99f4558fb33dd3b3346ed50eb713fab5b7e6c5ab69  bluez_5.72-0ubuntu5.8_arm64.deb
9577384a039e4ad15c73c0702d6c0829a558ad9b0e12151d16658f55414f4f15  libdw1t64_0.190-1.1ubuntu0.2_arm64.deb
10ea480f1dffd40caf87639a0685d5b6a99dbb1649d4f2326cc1c1b21a320a50  libelf1t64_0.190-1.1ubuntu0.2_arm64.deb
SUMS
awk '{print $2}' "$WORK/deb/SUMS" | while read -r f; do
  curl -fsSL -m 90 -o "$WORK/deb/$f" "https://launchpad.net/ubuntu/+archive/primary/+files/$f"
done
( cd "$WORK/deb" && shasum -a 256 -c SUMS )
docker run --rm --network none --platform linux/arm64 -v "$WORK:/o" ubuntu:24.04 bash -ec '
  cd /tmp; cp /o/deb/*.deb .
  for d in *.deb; do dpkg-deb -x $d x; done
  r=/o/root; mkdir -p $r/usr/bin $r/usr/libexec/bluetooth $r/usr/lib/immersive-bluez $r/usr/lib/systemd/system $r/usr/share/dbus-1/system.d
  cp x/usr/bin/{bluetoothctl,btmgmt,btmon} $r/usr/bin/
  cp x/usr/libexec/bluetooth/bluetoothd $r/usr/libexec/bluetooth/
  cp -L x/usr/lib/aarch64-linux-gnu/lib{dw,elf}.so.1 $r/usr/lib/immersive-bluez/
  ln -s /usr/lib/libbz2.so.1 $r/usr/lib/immersive-bluez/libbz2.so.1.0    # the Debian name for the same library
  cp x/usr/share/dbus-1/system.d/bluetooth.conf $r/usr/share/dbus-1/system.d/
  sed "/^\[Service\]/a Environment=LD_LIBRARY_PATH=/usr/lib/immersive-bluez" x/usr/lib/systemd/system/bluetooth.service > $r/usr/lib/systemd/system/bluetooth.service
  chmod -R a+rX $r'
mkdir -p "$WORK/root/etc/bluetooth" "$WORK/root/etc/modprobe.d"
cp "$CONF/main.conf" "$CONF/input.conf" "$WORK/root/etc/bluetooth/"
cp "$CONF/immersive-bluetooth.conf" "$WORK/root/etc/modprobe.d/"
COPYFILE_DISABLE=1 tar --no-xattrs --uid 0 --gid 0 -czf "$WORK/bluetooth.tar.gz" -C "$WORK/root" usr etc
remote() { sshpass -f "$PASSWORD_FILE" ssh -o StrictHostKeyChecking=accept-new -o PubkeyAuthentication=no -o LogLevel=ERROR "root@$HOST" "$@"; }
remote 'cat > /var/tmp/bluetooth.tar.gz' < "$WORK/bluetooth.tar.gz"
# --no-overwrite-dir and --keep-directory-symlink are not in busybox tar; the
# archive only holds directories that exist with the same owner on the image.
remote 'set -e; tar -xzf /var/tmp/bluetooth.tar.gz -C /; rm /var/tmp/bluetooth.tar.gz
  echo uhid > /etc/modules-load.d/immersive-bluetooth.conf
  modprobe uhid; systemctl stop bluetooth 2>/dev/null || true
  modprobe -r hci_uart && modprobe -r btbcm bluetooth 2>/dev/null || true
  modprobe hci_uart; sleep 3
  systemctl daemon-reload; systemctl reload dbus 2>/dev/null || true
  systemctl enable bluetooth.service 2>&1 | tail -1; systemctl reset-failed bluetooth.service || true; systemctl restart bluetooth.service; sleep 2
  systemctl is-active bluetooth.service; dmesg | grep "Bluetooth: hci0" | tail -4; bluetoothctl show | head -14'
