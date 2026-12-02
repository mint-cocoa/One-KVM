#!/usr/bin/env python3
"""Front-panel UI for GL.iNet Comet Pro (GL-RM10) running One-KVM.

Replaces the stock gl_kvm_gui.  Draws a 456x180 landscape UI, rotated onto the
180x456 portrait DSI framebuffer (/dev/fb0, BGRA), and reads the SPD2010 touch
panel (/dev/input/event0).

Pages (tap anywhere to switch):
  0  status   network icon, clock, IP address, K&M / HD-IN / HD-OUT / STREAM tiles
  1  details  One-KVM URL, Tailscale IP, uptime, temperature, memory

The backlight turns off after IDLE_OFF seconds without touch; the next touch
only wakes the screen.
"""
import os
import select
import socket
import struct
import subprocess
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont


W, H = 456, 180                     # logical landscape size
FB = "/dev/fb0"
FB_W, FB_H = 180, 456               # physical portrait framebuffer
TOUCH_DEV = "/dev/input/event0"
BACKLIGHT = "/sys/class/backlight/backlight/brightness"
FONT_DIR = "/etc/rm10-gui/fonts"
LT6911 = "/sys/bus/i2c/devices/1-002b"
LT86102 = "/sys/bus/i2c/devices/3-0038"
UDC = "/sys/class/udc/21500000.usb/state"
RKCIF = "/proc/rkcif-mipi-lvds"
ONEKVM_PORT = 8080
IDLE_OFF = int(os.environ.get("PANEL_IDLE_OFF", "120"))
BRIGHTNESS = int(os.environ.get("PANEL_BRIGHTNESS", "139"))

BG = (10, 12, 16)
FG = (236, 240, 245)
DIM = (128, 136, 148)
TILE = (26, 30, 38)
OK = (52, 199, 89)
WARN = (255, 179, 64)
OFF = (90, 96, 106)
ACCENT = (64, 156, 255)


def font(size, medium=False):
    name = "NotoSansCJK-Medium.otf" if medium else "NotoSansCJK-Regular.otf"
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


F_IP = font(40, True)
F_MED = font(18, True)
F_SM = font(14)
F_XS = font(12)


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def ipv4(ifname):
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", ifname],
                             capture_output=True, text=True, timeout=2).stdout
        for tok in out.split():
            if "/" in tok and tok[0].isdigit():
                return tok.split("/")[0]
    except Exception:
        pass
    return None


def link_up(ifname):
    return read(f"/sys/class/net/{ifname}/operstate") == "up"


def wifi_quality():
    # /proc/net/wireless: "wlan0: 0000   58.  -52.  ..."
    for line in read("/proc/net/wireless").splitlines()[2:]:
        parts = line.split()
        if parts and parts[0].startswith("wlan0"):
            try:
                return max(0, min(70, int(float(parts[2])))) / 70.0
            except (IndexError, ValueError):
                return None
    return None


def onekvm_listening():
    s = socket.socket()
    s.settimeout(0.3)
    try:
        s.connect(("127.0.0.1", ONEKVM_PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


def capture_fps():
    for line in read(RKCIF).splitlines():
        line = line.strip()
        if line.startswith("fps:"):
            try:
                return int(line.split(":")[1])
            except ValueError:
                return 0
    return 0


def short_res(raw):
    # "1920x1080@60" -> "1080p60"
    if "x" not in raw:
        return None
    try:
        geo, _, hz = raw.partition("@")
        h = geo.split("x")[1]
        return f"{h}p{hz}" if hz else f"{h}p"
    except IndexError:
        return None


def collect():
    eth = ipv4("eth0") if link_up("eth0") else None
    wlan = ipv4("wlan0") if link_up("wlan0") else None
    res = short_res(read(f"{LT6911}/resolution"))
    udc = read(UDC)
    hidg = os.path.exists("/dev/hidg0")
    return {
        "eth": eth,
        "wlan": wlan,
        "ts": ipv4("tailscale0"),
        "wifi_q": wifi_quality(),
        "hid": "on" if (udc == "configured" and hidg) else ("wait" if hidg else "off"),
        "udc": udc or "-",
        "hdin": res,
        "hdout": read(f"{LT86102}/hdmi_out") == "connected",
        "kvm": onekvm_listening(),
        "fps": capture_fps(),
    }


# ---------------------------------------------------------------- drawing

def draw_net_icon(d, x, y, st):
    if st["eth"]:
        # ethernet: small RJ45 outline
        d.rectangle([x, y + 3, x + 18, y + 15], outline=OK, width=2)
        d.rectangle([x + 5, y + 15, x + 13, y + 19], fill=OK)
        return
    q = st["wifi_q"]
    col = OK if st["wlan"] else OFF
    bars = 0 if q is None else 1 + int(q * 3.99)
    for i in range(4):
        h = 5 + i * 4
        c = col if (st["wlan"] and i < bars) else OFF
        d.rectangle([x + i * 6, y + 20 - h, x + i * 6 + 3, y + 20], fill=c)


def tile(d, x, y, w, h, title, value, state):
    d.rounded_rectangle([x, y, x + w, y + h], radius=10, fill=TILE)
    col = {"on": OK, "wait": WARN, "off": OFF}[state]
    d.ellipse([x + 10, y + 12, x + 20, y + 22], fill=col)
    d.text((x + 26, y + 8), title, font=F_MED, fill=FG)
    d.text((x + 10, y + 34), value, font=F_SM, fill=DIM if state == "off" else FG)


def centered(d, cx, y, text, f, fill):
    w = d.textlength(text, font=f)
    d.text((cx - w / 2, y), text, font=f, fill=fill)


def page_status(st):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    draw_net_icon(d, 12, 6, st)
    d.text((40, 6), "One-KVM", font=F_SM, fill=ACCENT if st["kvm"] else WARN)
    clock = time.strftime("%H:%M")
    d.text((W - 12 - d.textlength(clock, font=F_MED), 3), clock, font=F_MED, fill=FG)

    ip = st["eth"] or st["wlan"]
    if ip:
        centered(d, W / 2, 22, ip, F_IP, FG)
        label = ("Ethernet" if st["eth"] else "Wi-Fi") + " IP Address"
    else:
        centered(d, W / 2, 30, "No network", F_IP, WARN)
        label = "connect Ethernet or Wi-Fi"
    centered(d, W / 2, 74, label, F_XS, DIM)

    tw, th, gap, ty = 102, 64, 8, H - 64 - 10
    x0 = (W - (4 * tw + 3 * gap)) / 2
    tile(d, x0, ty, tw, th, "K&M",
         {"on": "connected", "wait": st["udc"], "off": "no gadget"}[st["hid"]], st["hid"])
    tile(d, x0 + (tw + gap), ty, tw, th, "HD-IN",
         st["hdin"] or "no signal", "on" if st["hdin"] else "off")
    tile(d, x0 + 2 * (tw + gap), ty, tw, th, "HD-OUT",
         "connected" if st["hdout"] else "none", "on" if st["hdout"] else "off")
    if not st["kvm"]:
        tile(d, x0 + 3 * (tw + gap), ty, tw, th, "STREAM", "service down", "wait")
    elif st["fps"] > 0:
        tile(d, x0 + 3 * (tw + gap), ty, tw, th, "STREAM", f"{st['fps']} fps", "on")
    else:
        tile(d, x0 + 3 * (tw + gap), ty, tw, th, "STREAM", "idle", "off")
    return img


def uptime_str():
    try:
        s = int(float(read("/proc/uptime").split()[0]))
    except (IndexError, ValueError):
        return "-"
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return f"{d}d {h}h {m}m" if d else f"{h}h {m}m"


def mem_str():
    info = {}
    for line in read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        info[k] = int(v.split()[0]) if v.split() else 0
    total, avail = info.get("MemTotal", 0), info.get("MemAvailable", 0)
    return f"{(total - avail) // 1024} / {total // 1024} MB" if total else "-"


def page_details(st):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((14, 6), "Details", font=F_MED, fill=FG)
    clock = time.strftime("%H:%M")
    d.text((W - 12 - d.textlength(clock, font=F_MED), 3), clock, font=F_MED, fill=FG)
    ip = st["eth"] or st["wlan"]
    temp = read("/sys/class/thermal/thermal_zone0/temp")
    rows = [
        ("Web UI", f"http://{ip}:{ONEKVM_PORT}" if ip else "-"),
        ("Ethernet", st["eth"] or "down"),
        ("Wi-Fi", st["wlan"] or "down"),
        ("Tailscale", st["ts"] or "off"),
        ("Uptime", uptime_str()),
        ("Temp / Mem", f"{int(temp) // 1000} C   {mem_str()}" if temp.isdigit() else mem_str()),
    ]
    y = 34
    for k, v in rows:
        d.text((14, y), k, font=F_SM, fill=DIM)
        d.text((120, y), v, font=F_SM, fill=FG)
        y += 23
    return img


PAGES = [page_status, page_details]


# ------------------------------------------------------------- framebuffer

class Framebuffer:
    def __init__(self):
        self.fd = os.open(FB, os.O_RDWR)
        self.last = None
        try:
            with open("/sys/class/graphics/fb0/blank", "w") as f:
                f.write("0")
        except OSError:
            pass

    def show(self, img):
        # Logical (lx, ly) -> framebuffer (ly, W-1-lx): rotate 90 degrees CCW.
        portrait = img.rotate(90, expand=True)
        rgb = np.asarray(portrait, dtype=np.uint8)
        bgra = np.empty((FB_H, FB_W, 4), dtype=np.uint8)
        bgra[..., 0] = rgb[..., 2]
        bgra[..., 1] = rgb[..., 1]
        bgra[..., 2] = rgb[..., 0]
        bgra[..., 3] = 255
        data = bgra.tobytes()
        if data == self.last:
            return
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.write(self.fd, data)
        self.last = data


def backlight(level):
    try:
        with open(BACKLIGHT, "w") as f:
            f.write(str(level))
    except OSError:
        pass


# ------------------------------------------------------------------- touch

EV_KEY, EV_ABS = 0x01, 0x03
BTN_TOUCH = 0x14A
ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x35, 0x36, 0x39
INPUT_EVENT = struct.Struct("llHHi")  # struct input_event on 64-bit Linux


class Touch:
    """Reads raw evdev events and yields logical (x, y) on finger release.

    python-evdev is not used: it fails to decode this panel's device strings.
    """

    def __init__(self):
        self.dev = None
        self.buf = b""
        self.x = self.y = None
        self.down = False
        try:
            self.dev = os.open(TOUCH_DEV, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            self.dev = None

    def fileno(self):
        return self.dev

    def _release(self, taps):
        if self.down:
            self.down = False
            taps.append(self._logical())

    def read_taps(self):
        taps = []
        try:
            while True:
                chunk = os.read(self.dev, INPUT_EVENT.size * 64)
                if not chunk:
                    break
                self.buf += chunk
        except (BlockingIOError, OSError):
            pass
        n = len(self.buf) // INPUT_EVENT.size
        for i in range(n):
            _, _, etype, code, value = INPUT_EVENT.unpack_from(self.buf, i * INPUT_EVENT.size)
            if etype == EV_ABS:
                if code == ABS_MT_POSITION_X:
                    self.x = value
                elif code == ABS_MT_POSITION_Y:
                    self.y = value
                elif code == ABS_MT_TRACKING_ID:
                    if value >= 0:
                        self.down = True
                    else:
                        self._release(taps)
            elif etype == EV_KEY and code == BTN_TOUCH:
                if value:
                    self.down = True
                else:
                    self._release(taps)
        self.buf = self.buf[n * INPUT_EVENT.size:]
        return [t for t in taps if t is not None]

    def _logical(self):
        # A release always counts as a tap; coordinates are best effort
        # (only page switching uses taps today).
        fx = self.x if self.x is not None else 0
        fy = self.y if self.y is not None else 0
        # framebuffer (fx, fy) -> logical (W-1-fy, fx)
        return (W - 1 - min(fy, W - 1), fx)


def main():
    fb = Framebuffer()
    touch = Touch()
    page = 0
    last_touch = time.monotonic()
    lit = True
    backlight(BRIGHTNESS)
    st = collect()
    next_poll = 0.0
    while True:
        now = time.monotonic()
        if now >= next_poll:
            st = collect()
            next_poll = now + 1.0
        if lit:
            fb.show(PAGES[page](st))
        if lit and IDLE_OFF > 0 and now - last_touch > IDLE_OFF:
            backlight(0)
            lit = False

        timeout = max(0.05, next_poll - time.monotonic())
        if touch.dev is None:
            time.sleep(timeout)
            continue
        r, _, _ = select.select([touch], [], [], timeout)
        if not r:
            continue
        taps = touch.read_taps()
        if not taps:
            continue
        last_touch = time.monotonic()
        if not lit:
            backlight(BRIGHTNESS)
            lit = True
            fb.last = None
            continue
        page = (page + 1) % len(PAGES)


if __name__ == "__main__":
    main()
