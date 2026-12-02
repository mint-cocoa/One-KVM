#!/bin/sh
# One-KVM boot mode switch for GL.iNet Comet Pro (GL-RM10, stock GLKVM firmware).
#
#   mode.sh enable   -> next boot: GL kvmd / kvmd-otg / usbdevice are skipped,
#                       One-KVM owns the USB gadget and the HDMI capture path
#   mode.sh disable  -> next boot: stock GL firmware behaviour (originals restored)
#   mode.sh status
#
# All changes live on the /userdata overlay; the read-only rootfs is untouched.
# Do NOT try to tear down the GL gadget at runtime (S50kvmd-otg stop): on
# firmware 1.10.x this triggers a kernel Oops in kvmd-otg and the unit reboots.
D=/userdata/onekvm
FLAG=$D/enabled
HOOK=/etc/kvmd/user/scripts/S90onekvm
GUARDED="/etc/init.d/S50usbdevice.sh /etc/init.d/S50kvmd-otg /etc/init.d/S98kvmd"
GUARD='[ "$1" = start ] && [ -f /userdata/onekvm/enabled ] && { echo "skipped: one-kvm mode"; exit 0; }  # onekvm-guard'

case "$1" in
enable)
  [ -x $D/one-kvm ] || { echo "missing $D/one-kvm"; exit 1; }
  mkdir -p $D/orig /etc/kvmd/user/scripts
  for f in $GUARDED; do
    b=$D/orig/$(basename $f)
    [ -f $b ] || cp -p $f $b
    grep -q 'onekvm-guard' $f || sed -i "1a $GUARD" $f
  done
  cat > $HOOK <<'EOF'
#!/bin/sh
D=/userdata/onekvm
[ "$1" = start ] || exit 0
[ -f $D/enabled ] || exit 0
(
  # LT86102 splitter must be told to route HD IN to the LT6911C capture chip.
  for i in $(seq 1 30); do pgrep -f lt86102sxe_setup >/dev/null && break; sleep 1; done
  sleep 2
  pkill -USR1 -f /usr/sbin/lt86102sxe_setup
  [ -f $D/one-kvm.log ] && mv -f $D/one-kvm.log $D/one-kvm.log.1
  while [ -f $D/enabled ]; do
    $D/one-kvm -d $D/data -p 8080 -l info >> $D/one-kvm.log 2>&1
    echo "one-kvm exited rc=$? $(date)" >> $D/one-kvm.log
    sleep 5
  done
) > /dev/null 2>&1 < /dev/null &
EOF
  chmod +x $HOOK
  touch $FLAG
  echo "enabled; reboot to apply"
  ;;
disable)
  rm -f $FLAG $HOOK
  for f in $GUARDED; do b=$D/orig/$(basename $f); [ -f $b ] && cp -p $b $f; done
  echo "disabled; originals restored; reboot to apply"
  ;;
status)
  echo "flag: $([ -f $FLAG ] && echo on || echo off)"
  for f in $GUARDED; do echo "$f guard: $(grep -c onekvm-guard $f)"; done
  echo "hook: $([ -f $HOOK ] && echo present || echo absent)"
  echo "one-kvm: $(pgrep -f "$D/one-kvm -d" | tr '\n' ' ')  kvmd: $(pgrep -f '[k]vmd/main' | tr '\n' ' ')"
  echo "gadgets: $(ls /sys/kernel/config/usb_gadget/ 2>/dev/null | tr '\n' ' ')"
  ;;
*) echo "usage: $0 enable|disable|status";;
esac
