# One-KVM on GL.iNet Comet Pro (GL-RM10)

Unofficial port. Runs One-KVM in place of the stock GLKVM `kvmd` stack on a
GL-RM10, without reflashing. Not affiliated with GL.iNet or the One-KVM project.

## Tested hardware / firmware

| Item | Value |
|---|---|
| Device | GL.iNet Comet Pro, GL-RM10 |
| SoC | Rockchip RV1126B-P (4x Cortex-A53, 1 GB) |
| HDMI capture | Lontium LT6911C (HDMI -> MIPI CSI2 -> rkcif), LT86102SXE splitter |
| Firmware | RM10 V1.10.1 release2, Buildroot 2024.02, Linux 6.1.141, glibc 2.41 |
| One-KVM | v0.2.9 (`v261101`) + the patch on this branch |

Verified on 2026-12-02:

- Capture `/dev/video0` (rkcif) NV12 1920x1080, ~59 fps (driver counter)
- H.264 WebRTC via `h264_rkmpp` hardware encoder, direct NV12 input
- MJPEG stream
- USB OTG HID (keyboard + absolute mouse) recognised by a Windows 11 target

Not yet tested: resolution changes at runtime, MSD (virtual media), audio,
long-run stability, latency measurement, `mode.sh disable` round trip.

## Why a patch is needed

The LT6911C driver does not implement `VIDIOC_QUERY_DV_TIMINGS` (returns
`ENOTTY`), so upstream One-KVM always reports *no signal*. The vendor driver
instead exports the locked input in sysfs:

```
/sys/bus/i2c/devices/1-002b/name        -> lt6911c...
/sys/bus/i2c/devices/1-002b/resolution  -> 1920x1080@60  | "no signal"
```

`src/video/capture/linux.rs` now falls back to that attribute when the DV
timings ioctl fails, and sets the rkcif crop (`VIDIOC_S_SELECTION`) to the full
frame after `S_FMT`.

## Build (aarch64)

Uses the project's own cross image (Debian 12, ffmpeg-rockchip / MPP).

```sh
# web UI
docker run --rm -v "$PWD:/src" -w /src/web node:24-bookworm \
  sh -c "npm install && npm run build"

# cross image + binary
docker build -f build/cross/Dockerfile.arm64 -t onekvm-cross-arm64:local .
docker run --rm -v "$PWD:/src" -v onekvm-target:/target -w /src \
  -e CARGO_TARGET_DIR=/target onekvm-cross-arm64:local \
  sh -c "cargo build --release --locked --target aarch64-unknown-linux-gnu --features rkmpp \
         && cp /target/aarch64-unknown-linux-gnu/release/one-kvm /src/one-kvm-aarch64"
```

## Install on the RM10

Root SSH must be enabled on the device.

```sh
scp one-kvm-aarch64 root@<rm10>:/userdata/onekvm/one-kvm
scp contrib/gl-rm10/mode.sh root@<rm10>:/userdata/onekvm/mode.sh
ssh root@<rm10> 'chmod +x /userdata/onekvm/one-kvm /userdata/onekvm/mode.sh \
  && /userdata/onekvm/mode.sh enable && reboot'
```

Open `http://<rm10>:8080`, run the setup wizard, choose **USB OTG** as HID
driver (UDC `21500000.usb`). Video device is auto-detected as `rkcif (video0)`.

Revert to stock:

```sh
/userdata/onekvm/mode.sh disable && reboot
```

## What `mode.sh enable` changes

- Adds a one-line guard to these init scripts so `start`, `restart` and
  `reload` are skipped while `/userdata/onekvm/enabled` exists (`restart` must
  be blocked too, because `gl_kvm_monitor` restarts the GUI):

  | Script | What it is |
  |---|---|
  | `S50usbdevice.sh`, `S50kvmd-otg` | GL USB gadget (would hold all 4 HID slots) |
  | `S98kvmd`, `S98kvmd-media`, `S99kvmd-janus` | GL kvmd / media / Janus |
  | `S99rkipc` | Rockchip IPC daemon (holds VENC and DRM, resets the UDC) |
  | `S99gl-cloud`, `S99gl-pion` | GL cloud / remote access |
  | `S39gl-kvm-gui` | stock touchscreen UI, replaced by `onekvm-panel.py` |

  Originals are backed up to `/userdata/onekvm/orig/`.
- Installs `/etc/kvmd/user/scripts/S90onekvm` (run by the stock `S99custom`),
  which
  1. loads the `kmpp`/`rockit` modules (`kvmd-load-rockit-modules`) — they
     provide `/dev/mpp_service`; without it One-KVM falls back to `libx264`,
  2. sends `SIGUSR1` to `lt86102sxe_setup` to route HD IN to the capture chip,
  3. supervises `one-kvm` and `onekvm-panel.py`.

Kept running: `gl_kvm_monitor` (network/AP/NTP), `lt86102sxe_setup`, connman,
Tailscale. With the stock stack skipped, used RAM after boot drops from about
218 MB to about 110 MB.

All of it is on the `/userdata` overlay. A firmware update may reset it.

## Front touchscreen (`onekvm-panel.py`)

Replacement for `gl_kvm_gui`, using the Python 3 / Pillow / numpy already in
the stock rootfs and the stock Noto CJK fonts.

- Display: 180x456 MIPI-DSI panel exposed as `/dev/fb0` (BGRA). The UI is drawn
  at 456x180 landscape and rotated 90° CCW, matching the stock orientation.
- Touch: SPD2010 on `/dev/input/event0`, read as raw `input_event`s
  (python-evdev fails on this device's strings).
- Status page: network icon, clock, IP address, and tiles for K&M (UDC state),
  HD-IN (LT6911C resolution), HD-OUT (LT86102 output), STREAM (rkcif fps).
- Tap: switches to a details page (web UI URL, Ethernet / Wi-Fi / Tailscale
  IPs, uptime, temperature, memory) and back.
- Backlight turns off after 120 s idle (`PANEL_IDLE_OFF`); a tap wakes it.

Install with the other files:

```sh
scp contrib/gl-rm10/onekvm-panel.py root@<rm10>:/userdata/onekvm/
```

## Caveats

- The kernel exposes only 4 HID function slots and the stock gadget uses all of
  them, so One-KVM can only own the UDC if the GL gadget is never created —
  hence the boot-mode switch.
- Stopping the GL gadget at runtime (`/etc/init.d/S50kvmd-otg stop`) crashed
  the kernel (Oops in `kvmd-otg`, `kernfs_remove_by_name_ns`) on this firmware.
- In One-KVM mode the GL web UI, GL cloud and GL app features are unavailable.
  SSH and Tailscale keep working.
- The web UI forwards keystrokes only while the video area has focus (click it).

License: same as upstream (AGPL-3.0).
