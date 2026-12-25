"""Optional Qt 6 device launcher for scrcpy."""
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sys
import secrets
import time
import threading
from queue import SimpleQueue
from zeroconf import Zeroconf, IPVersion

import segno

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPen, QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QSpinBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)


def executable(name):
    if os.getenv(name.upper()):
        return os.environ[name.upper()]
    filename = name + (".exe" if os.name == "nt" else "")
    for folder in Path(__file__).resolve().parents[:2]:
        if (folder / filename).is_file():
            return str(folder / filename)
    return shutil.which(name) or name


def endpoint(value):
    host, _, port = value.strip().rpartition(":")
    try:
        address = ipaddress.IPv4Address(host)
        if port.isascii() and port.isdecimal() and 0 < int(port) <= 65535:
            return f"{address}:{int(port)}"
    except ValueError:
        pass
    return None


def services(output):
    result = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        name, kind, address = parts
        kind = kind.rstrip(".")
        if kind in ("_adb-tls-connect._tcp", "_adb-tls-pairing._tcp", "_adb._tcp") and endpoint(address):
            result[(name, kind)] = address
    return result


def resolve_pairing(name, stop, results):
    """Query the exact QR instance even when adb misses the PTR announcement."""
    service = "_adb-tls-pairing._tcp.local."
    try:
        with Zeroconf(ip_version=IPVersion.V4Only) as zc:
            while not stop.is_set():
                info = zc.get_service_info(service, name + "." + service, timeout=1500)
                if info:
                    for host in info.parsed_addresses(IPVersion.V4Only):
                        addr = endpoint(f"{host}:{info.port}")
                        if addr:
                            results.put(addr)
                            return
                stop.wait(.3)
    except Exception as error:
        results.put(type(error).__name__)


def pairing_image(name, password):
    qr = segno.make_qr(f"WIFI:T:ADB;S:{name};P:{password};;")
    image = QPixmap()
    from io import BytesIO
    buffer = BytesIO()
    qr.save(buffer, kind="png", scale=7, border=4)
    image.loadFromData(buffer.getvalue())
    return image


def wireless_target(serial, addresses, records):
    hosts = set(re.findall(r"\binet\s+([0-9.]+)/", addresses))
    candidates = [addr for (name, kind), addr in records.items()
                  if kind == "_adb-tls-connect._tcp"
                  and name.rpartition("-")[0] == "adb-" + serial
                  and addr.split(":")[0] in hosts]
    return candidates[0] if len(candidates) == 1 else None


def devices(output):
    found = {}
    for line in output.splitlines():
        if line.startswith(("List of devices", "*", "adb:")) or len(line.split()) < 2:
            continue
        serial, info = line.split(None, 1)
        fields = info.split()
        if not serial or not fields:
            continue
        model = next((s[6:].replace("_", " ") for s in fields if s.startswith("model:")), "")
        found[serial] = (fields[0], model)
    return found


def icon(kind):
    pix = QPixmap(96, 96)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    color = {"Phone": "#68dcce", "Tablet": "#aca4ff", "Display": "#75baff"}[kind]
    p.setBrush(QColor(color))
    p.setOpacity(.13)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(0, 0, 96, 96, 24, 24)
    p.setOpacity(1)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(color), 4))
    w, h = {"Phone": (30, 54), "Tablet": (44, 54), "Display": (60, 38)}[kind]
    p.drawRoundedRect(48-w//2, 48-h//2, w, h, 6, 6)
    p.drawLine(41, 67 if h == 54 else 75, 55, 67 if h == 54 else 75)
    p.end()
    return pix


def button(label, action, primary=False):
    b = QPushButton(label)
    b.setObjectName("primary" if primary else "secondary")
    b.clicked.connect(lambda: action())
    return b


def label(text, style=""):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setStyleSheet(style)
    return item


PRESETS = {
    "scrcpy defaults": {},
    "TV · 360p": {"size": 640, "rate": 1000, "fps": 20, "codec": "h264", "mute": True},
    "Balanced · 720p": {"size": 1280, "rate": 4000, "fps": 30},
    "High quality · 1080p": {"size": 1920, "rate": 8000, "fps": 60},
}


def stream_args(profile):
    args = []
    for field, flag, suffix in (("size", "max-size", ""), ("rate", "video-bit-rate", "K"),
                                ("fps", "max-fps", ""), ("codec", "video-codec", "")):
        if profile.get(field):
            args.append(f"--{flag}={profile[field]}{suffix}")
    if profile.get("mute"):
        args.append("--no-audio")
    return args


class StreamControls:
    def __init__(self, form, profile):
        form.addRow(label("Streaming", "color:#68dcce;font-size:16px;font-weight:600"))
        self.preset = QComboBox()
        self.preset.addItems([*PRESETS, "Custom"])
        form.addRow("Preset", self.preset)
        self.fields = {}
        for key, title, unit, limit, step in (
            ("size", "Longest edge", " px", 8192, 160),
            ("rate", "Video bitrate", " kbps", 200000, 500),
            ("fps", "Frame rate", " fps", 240, 5),
        ):
            spin = QSpinBox()
            spin.setRange(0, limit)
            spin.setSingleStep(step)
            spin.setSuffix(unit)
            spin.setSpecialValueText("Default")
            spin.valueChanged.connect(self.refresh)
            self.fields[key] = spin
            form.addRow(title, spin)
        self.codec = QComboBox()
        self.codec.addItems(["Default", "H.264", "H.265", "AV1", "VP8", "VP9"])
        self.codec.currentIndexChanged.connect(self.refresh)
        form.addRow("Video codec", self.codec)
        self.mute = QCheckBox("Disable audio forwarding")
        self.mute.toggled.connect(self.refresh)
        form.addRow(self.mute)
        self.note = label("", "color:#aab6c6;font-size:13px")
        form.addRow(self.note)
        self.preset.activated.connect(self.choose)
        self.load(profile)

    def choose(self, index):
        name = self.preset.itemText(index)
        if name in PRESETS:
            self.load(PRESETS[name])

    def load(self, profile):
        for key, field in self.fields.items():
            field.setValue(profile.get(key, 0))
        self.codec.setCurrentIndex(["", "h264", "h265", "av1", "vp8", "vp9"].index(
            profile.get("codec", "")))
        self.mute.setChecked(profile.get("mute", False))
        self.refresh()

    def values(self):
        result = {k: v.value() for k, v in self.fields.items() if v.value()}
        if self.codec.currentIndex():
            result["codec"] = self.codec.currentText().lower().replace(".", "")
        if self.mute.isChecked():
            result["mute"] = True
        return result

    def refresh(self):
        profile = self.values()
        self.preset.setCurrentText(next((n for n, v in PRESETS.items() if v == profile), "Custom"))
        size = profile.get("size")
        hint = f"Up to {size} × {round(size * 9 / 16)} on 16:9" if size else "Native resolution"
        self.note.setText(hint + "  •  Applies to the next session")


class Launcher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("scrcpy  /  Devices")
        self.setWindowIcon(QIcon(icon("Phone")))
        self.resize(920, 620)
        self.settings = QSettings("scrcpy", "Devices")
        self.saved = json.loads(self.settings.value("devices", "{}"))
        self.live = {}
        self.jobs = {}
        self.adb = executable("adb")
        self.client = executable("scrcpy")
        if getattr(sys, "frozen", False):
            folder = Path(sys.executable).parent
            self.client = str(folder / "scrcpy-cli.exe")
            self.adb = str(folder / "adb.exe")
        self.columns = 0
        self.nearby = {}
        self.retry = {}
        self.autojoin = json.loads(self.settings.value("autojoin", "{}"))
        # Older builds recorded models only after ADB reported an online device.
        for entry in self.saved.values():
            service = entry.get("service", "")
            if entry.get("model") and service.endswith("._adb-tls-connect._tcp"):
                self.autojoin.setdefault(service, True)
        self.hidden = set(json.loads(self.settings.value("hidden", "[]")))
        self.pending = None
        self.qr = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        header = QHBoxLayout()
        root.addLayout(header)
        header.addWidget(label("scrcpy", "font-size:24px;font-weight:700;color:#69dfcf"))
        header.addStretch()
        header.addWidget(button("Refresh", self.scan))
        header.addWidget(button("Pair with code", self.pair))
        header.addWidget(button("Pair with QR", self.show_qr, True))
        bar = QHBoxLayout()
        root.addLayout(bar)
        self.address = QLineEdit()
        self.address.setPlaceholderText("Wireless debugging address   •   192.168.1.8:38521")
        self.address.returnPressed.connect(self.connect_device)
        bar.addWidget(self.address)
        bar.addWidget(button("Connect", self.connect_device, True))
        self.notice = label("Checking ADB…", "color:#f4c88b")
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.notice)
        row = QHBoxLayout()
        root.addLayout(row)
        row.addWidget(label("My devices", "font-size:20px;font-weight:600"))
        row.addStretch()
        self.count = label("", "color:#99acc1")
        self.restore = button("Show hidden devices", self.restore_devices)
        row.addWidget(self.restore)
        row.addWidget(self.count)
        self.scroll = QScrollArea()
        root.addWidget(self.scroll)
        self.scroll.setWidgetResizable(True)
        self.panel = QWidget()
        self.grid = QGridLayout(self.panel)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.panel)
        self.draw()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.scan)
        self.timer.start(4000)
        self.scan()

    def run(self, key, program, args, done, secret=None):
        if key in self.jobs:
            return
        proc = QProcess(self)
        self.jobs[key] = proc
        env = QProcessEnvironment.systemEnvironment()
        env.insert("ADB", self.adb)
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        output = bytearray()

        def read():
            output.extend(bytes(proc.readAllStandardOutput()))
            if key[0] == "mirror":
                del output[:-4096]

        def finish(ok, error=""):
            if self.jobs.get(key) is not proc:
                return
            del self.jobs[key]
            read()
            result = output.decode(errors="replace").strip()
            if secret:
                result = result.replace(secret, "******")
            proc.deleteLater()
            done(ok, error or result)
            if key[0] not in ("scan", "mdns"):
                self.draw()
                self.scan()

        def failed(reason):
            if reason == QProcess.ProcessError.FailedToStart:
                finish(False, f"Cannot start {program}. Check the executable path.")

        proc.readyReadStandardOutput.connect(read)
        proc.errorOccurred.connect(failed)
        proc.finished.connect(lambda code, status: finish(
            code == 0 and status == QProcess.ExitStatus.NormalExit))
        if secret:
            def send_password():
                proc.write((secret + "\n").encode())
                proc.closeWriteChannel()

            proc.started.connect(send_password)
        if key[0] != "mirror":
            timeout = QTimer(proc)
            timeout.setSingleShot(True)
            timeout.timeout.connect(proc.kill)
            timeout.start(30000)
        proc.start(program, args)
        if key[0] not in ("scan", "mdns"):
            self.draw()

    def scan(self):
        self.run(("scan", ""), self.adb, ["devices", "-l"], self.scanned)

        self.discover()

    def discover(self):
        self.run(("mdns", ""), self.adb, ["mdns", "services"], self.discovered)

    def show_qr(self):
        if any(key[0] == "pair" for key in self.jobs):
            self.notice.setText("Waiting for the current pairing attempt to finish.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Pair with QR")
        box = QVBoxLayout(dialog)
        box.addWidget(label("On Android, open Developer options → Wireless debugging."))
        box.addWidget(label("Choose “Pair device with QR code” and scan below."))
        name = "studio-" + secrets.token_hex(6)
        password = secrets.token_hex(12)
        image = QLabel()
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setPixmap(pairing_image(name, password))
        box.addWidget(image)
        status = label("Waiting for scan on the same Wi-Fi network…")
        box.addWidget(status)
        box.addWidget(button("Cancel", dialog.reject))
        self.qr = (name, password, dialog, status)
        stop = threading.Event()
        results = SimpleQueue()
        threading.Thread(target=resolve_pairing, args=(name, stop, results),
                         daemon=True).start()
        started = time.monotonic()
        attempts = 0
        fallback = ""

        def check():
            nonlocal attempts, fallback
            if not self.qr:
                return
            if not results.empty():
                result = results.get()
                if endpoint(result):
                    self.accept_qr(result)
                    return
                fallback = "Direct lookup unavailable (" + result + "). "
            if attempts % 4 == 0:
                self.discover()
                left = max(0, 120 - int(time.monotonic() - started))
                status.setText(f"{fallback}Waiting for phone announcement • {left}s remaining")
            attempts += 1

        status.setWordWrap(True)
        poll = QTimer(dialog)
        poll.timeout.connect(check)
        poll.start(250)
        expiry = QTimer(dialog)
        expiry.setSingleShot(True)
        expiry.timeout.connect(dialog.reject)
        expiry.start(120000)
        dialog.exec()
        stop.set()
        if not expiry.isActive():
            self.notice.setText("QR expired. Open Pair with QR for a fresh code.")
        self.qr = None
        poll.stop()
        dialog.deleteLater()

    def accept_qr(self, target):
        if self.qr:
            _, password, dialog, _ = self.qr
            self.qr = None
            dialog.accept()
            self.start_pair(target, password)

    def discovered(self, ok, output):
        if not ok:
            if self.qr:
                self.qr[3].setText("ADB discovery unavailable. Try pairing with a code.")
            return
        records = services(output)
        if self.qr:
            name, password, dialog, status = self.qr
            target = records.get((name, "_adb-tls-pairing._tcp"))
            if target:
                self.accept_qr(target)
        nearby = {addr: (name, kind) for (name, kind), addr in records.items()
                  if kind != "_adb-tls-pairing._tcp"}
        if self.nearby != nearby:
            self.nearby = nearby
            self.draw()
        if self.pending:
            host, deadline = self.pending
            if time.monotonic() > deadline:
                self.pending = None
                self.notice.setText("Paired. Use Connect on the device card when it appears.")
                return
            for addr, (name, kind) in nearby.items():
                if kind == "_adb-tls-connect._tcp" and addr.split(":")[0] == host:
                    self.pending = None
                    if self.online_key(addr):
                        self.notice.setText("Paired and connected.")
                    else:
                        self.connect_device(addr)
                    break

        self.sync_wireless()

    def set_autojoin(self, service, enabled):
        if enabled is None:
            self.autojoin.pop(service, None)
        else:
            self.autojoin[service] = enabled
        self.retry.pop(service, None)
        self.settings.setValue("autojoin", json.dumps(self.autojoin))

    def sync_wireless(self, connect=True):
        now = time.monotonic()
        for addr, (name, kind) in self.nearby.items():
            if kind != "_adb-tls-connect._tcp":
                continue
            service = f"{name}.{kind}"
            if self.online_key(addr):
                if service not in self.autojoin:
                    self.set_autojoin(service, True)
                self.retry.pop(service, None)
                continue
            if (not connect or not self.autojoin.get(service) or service in self.hidden
                    or addr in self.hidden or ("connect", addr) in self.jobs
                    or any(job[0] in ("pair", "wifi") for job in self.jobs)):
                continue
            previous, due, delay = self.retry.get(service, (None, 0, 0))
            if previous == addr and now < due:
                continue
            delay = min(120, delay * 2) if previous == addr else 8
            self.retry[service] = (addr, now + delay, delay)
            self.run(("connect", addr), self.adb, ["connect", addr], self.rejoined)

    def rejoined(self, ok, output):
        if ok and re.search(r"(?m)^(already )?connected to ", output):
            self.notice.setText("Wi-Fi reconnected. " + output.splitlines()[-1])
        elif not self.notice.text() or self.notice.text().startswith("Wi-Fi reconnect"):
            self.notice.setText("Wi-Fi reconnect pending. Check Wireless debugging and PC authorization.")

    def online_key(self, addr):
        name, kind = self.nearby[addr]
        for key in (addr, f"{name}.{kind}", f"{name}.{kind}."):
            if self.live.get(key, ("",))[0] == "device":
                return key
        return None

    def scanned(self, ok, output):
        if not ok or "List of devices attached" not in output:
            self.notice.setText("ADB scan failed. " + output[-300:])
            current = {}
        else:
            if self.notice.text().startswith(("Checking ADB", "ADB scan failed")):
                self.notice.clear()
            current = devices(output)
        if self.live == current:
            return
        self.live = current
        self.sync_wireless(connect=False)
        for serial, (state, model) in current.items():
            if state == "device":
                entry = self.saved.setdefault(serial, {})
                if model:
                    entry["model"] = model
        self.save()

    def save(self):
        self.settings.setValue("devices", json.dumps(self.saved))
        self.draw()

    def switch_wifi(self, serial):
        key = ("wifi", serial)
        self.notice.setText(f"Finding encrypted Wi-Fi for {serial}…")

        def addresses_ready(ok, addresses):
            if not ok or "inet " not in addresses:
                self.notice.setText("Keep USB connected, authorize debugging and join Wi-Fi.")
                return

            def discovered(ok, output):
                records = services(output) if ok else {}
                target = wireless_target(serial, addresses, records)
                if not target:
                    self.notice.setText("No unique encrypted service matched this phone. "
                                        "Enable Wireless debugging on the same network and retry.")
                    return
                self.discovered(True, output)
                online = self.online_key(target)

                def verified(ok, identity):
                    if ok and identity == serial:
                        self.notice.setText(f"Wi-Fi verified for {serial} at {target}. "
                                            "You can unplug USB and open the Wi-Fi card.")
                    else:
                        self.notice.setText("Could not verify the wireless device. Keep USB connected.")

                def connected(ok, result):
                    if not ok or not re.search(r"(?m)^(already )?connected to ", result):
                        self.notice.setText(f"Wi-Fi connection failed for {serial}. "
                                            "Check USB authorization and Wireless debugging. "
                                            + result[-140:])
                        return
                    self.run(key, self.adb, ["-s", online or target, "shell", "getprop",
                                             "ro.serialno"], verified)

                if online:
                    self.run(key, self.adb, ["-s", online, "shell", "getprop",
                                             "ro.serialno"], verified)
                else:
                    self.run(key, self.adb, ["connect", target], connected)

            self.run(key, self.adb, ["mdns", "services"], discovered)

        self.run(key, self.adb, ["-s", serial, "shell", "ip", "-4", "-o", "addr", "show"],
                 addresses_ready)

    def connect_device(self, serial=None):
        target = endpoint(serial or self.address.text())
        if not target:
            self.notice.setText("Enter the IPv4 address and connection port from Wireless debugging.")
            return
        self.notice.setText(f"Connecting to {target}…")

        def connected(ok, output):
            if ok and re.search(r"(?m)^(already )?connected to ", output):
                self.saved.setdefault(target, {})
                self.save()
                self.notice.setText(f"Connected to {target}")
            else:
                self.notice.setText((output[-240:] or "Connection failed.") +
                                    " If the phone does not trust this PC, use Pair with QR.")

        self.run(("connect", target), self.adb, ["connect", target], connected)

    def pair(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Pair over Wi-Fi")
        form = QFormLayout(dialog)
        form.addRow(label("Android → Wireless debugging → Pair device with pairing code"))
        address = QLineEdit()
        code = QLineEdit()
        code.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Pairing IP and port", address)
        form.addRow("Six-digit code", code)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        submit = buttons.addButton("Pair", QDialogButtonBox.ButtonRole.AcceptRole)
        submit.setEnabled(False)

        def validate():
            submit.setEnabled(bool(endpoint(address.text()) and re.fullmatch("[0-9]{6}", code.text())))

        address.textChanged.connect(validate)
        code.textChanged.connect(validate)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            target = endpoint(address.text())
            self.start_pair(target, code.text())
        dialog.deleteLater()

    def start_pair(self, target, password):
        self.pending = None
        self.notice.setText(f"Pairing with {target}…")

        def paired(ok, output):
            if ok and "Successfully paired" in output:
                self.notice.setText("Paired. Looking for the connection port…")
                self.pending = (target.split(":")[0], time.monotonic() + 30)
            else:
                detail = output.replace("Enter pairing code:", "").strip()
                self.notice.setText(
                    f"Pairing failed at {target}. Keep the phone’s pairing screen open "
                    "and check that Wi-Fi allows devices to reach each other. "
                    + detail[-180:])

        self.run(("pair", target), self.adb, ["pair", target], paired, password)

    def mirror(self, serial):
        if self.live.get(serial, ("",))[0] != "device":
            return
        self.notice.clear()

        def ended(ok, output):
            if not ok:
                self.notice.setText(f"{serial} • " + (output[-350:] or "Session ended unexpectedly."))

        args = ["--serial", serial] + stream_args(self.saved.get(serial, {}).get("stream", {}))
        self.run(("mirror", serial), self.client, args, ended)

    def identity(self, serial):
        if serial in self.nearby:
            return ".".join(self.nearby[serial])
        return self.saved.get(serial, {}).get("service", serial.rstrip("."))

    def forget_device(self, serial):
        service = self.identity(serial)
        self.set_autojoin(service, None)
        if serial in self.nearby or service != serial or serial in self.live or "._adb" in serial:
            self.hidden.add(service)
        self.saved.pop(serial, None)
        self.settings.setValue("hidden", json.dumps(sorted(self.hidden)))
        self.save()

    def restore_devices(self):
        self.hidden.clear()
        self.settings.remove("hidden")
        self.draw()

    def edit(self, serial):
        entry = self.saved.get(serial, {})
        dialog = QDialog(self)
        dialog.setWindowTitle("Device settings")
        form = QFormLayout(dialog)
        name = QLineEdit(entry.get("name", ""))
        name.setPlaceholderText(entry.get("model", serial))
        kind = QComboBox()
        kind.addItems(["Phone", "Tablet", "Display"])
        kind.setCurrentText(entry.get("kind", "Phone"))
        form.addRow("Name", name)
        form.addRow("Icon", kind)
        service = self.identity(serial)
        auto = QCheckBox("Reconnect automatically over Wi-Fi")
        if service in self.autojoin:
            auto.setChecked(self.autojoin[service])
            form.addRow(auto)
        address = QLineEdit(serial)
        if endpoint(serial) and serial not in self.live:
            form.addRow("Connection address", address)
        stream = StreamControls(form, entry.get("stream", {}))
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        form.addRow(actions)
        if self.live.get(serial, ("",))[0] in ("", "offline"):
            forget = actions.addButton("Forget", QDialogButtonBox.ButtonRole.DestructiveRole)
            forget.clicked.connect(lambda: dialog.done(2))
        result = dialog.exec()
        target = address.text().strip()
        if result == 2:
            self.forget_device(serial)
        elif result == 1:
            if target != serial:
                if not endpoint(target) or target in self.saved:
                    self.notice.setText("Use a valid IPv4 address and port that is not already saved.")
                    return
                self.saved.pop(serial, None)
            if target != serial:
                entry.pop("service", None)
            if service in self.autojoin:
                self.set_autojoin(service, auto.isChecked())
            self.saved[target] = dict(entry, name=name.text().strip(), kind=kind.currentText(),
                                      stream=stream.values())
        dialog.deleteLater()
        self.save()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.columns != max(1, (self.width()-64)//276):
            self.draw()

    def draw(self):
        self.columns = max(1, (self.width()-64)//276)
        while self.grid.count():
            old = self.grid.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for col in range(max(self.grid.columnCount(), self.columns)):
            self.grid.setColumnStretch(col, int(col < self.columns))
        online = sum(state == "device" for state, _ in self.live.values())
        self.count.setText(f"{online} online")
        serials = self.device_keys()
        self.restore.setVisible(bool(self.hidden))
        if not serials:
            self.grid.addWidget(label("Connect a USB device with USB debugging enabled, or pair over Wi-Fi.",
                                      "color:#a5b7cb;padding:16px 0"), 0, 0, 1, self.columns)
        for i, serial in enumerate(serials):
            self.grid.addWidget(self.card(serial), i//self.columns, i%self.columns)

    def device_keys(self):
        changed = False
        serials = list(dict.fromkeys([*self.live, *self.saved]))
        for addr, (name, kind) in self.nearby.items():
            key = self.online_key(addr) or addr
            service = f"{name}.{kind}"
            for old in list(self.saved):
                if old == key or old in self.live or (old in self.nearby and old != addr):
                    continue
                if old in (addr, service, service + ".") or self.saved[old].get("service") == service:
                    self.saved[key] = {**self.saved.pop(old), **self.saved.get(key, {})}
                    changed = True
                    serials.remove(old)
            if key in self.saved and self.saved[key].get("service") != service:
                self.saved[key]["service"] = service
                changed = True
            if key not in serials:
                serials.append(key)
        if changed:
            self.settings.setValue("devices", json.dumps(self.saved))
        visible = []
        before = self.hidden.copy()
        for serial in serials:
            key = self.identity(serial)
            if self.live.get(serial, ("",))[0] == "device":
                self.hidden.discard(key)
                self.hidden.discard(serial)
            if key not in self.hidden and serial not in self.hidden:
                visible.append(serial)
        if before != self.hidden:
            self.settings.setValue("hidden", json.dumps(sorted(self.hidden)))
        return visible

    def card(self, serial):
        entry = self.saved.get(serial, {})
        state, model = self.live.get(serial, ("disconnected", ""))
        ready = state == "device"
        running = ("mirror", serial) in self.jobs
        tile = QFrame()
        tile.setObjectName("tile")
        box = QVBoxLayout(tile)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(9)
        row = QHBoxLayout()
        glyph = QLabel()
        glyph.setPixmap(icon(entry.get("kind", "Phone")).scaledToWidth(
            48, Qt.TransformationMode.SmoothTransformation))
        row.addWidget(glyph)
        row.addStretch()
        status = "Online" if ready else state.capitalize()
        if ready and (endpoint(serial) or "._adb" in serial):
            status = "Wi-Fi online"
        if serial in self.nearby and state == "disconnected":
            status = "Nearby"
        row.addWidget(label("●  " + status, "color:" + ("#68dcce" if ready else "#aab6c6")))
        box.addLayout(row)
        title = entry.get("name") or model or entry.get("model") or "Android device"
        for value, style in [(title, "font-size:17px;font-weight:600"), (serial, "color:#9badc4")]:
            item = label(value, style)
            item.setToolTip(value)
            item.setMinimumWidth(0)
            item.setMaximumWidth(max(185, (self.width()-84)//self.columns-52))
            item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(item)
        profile = entry.get("stream")
        if profile:
            summary = []
            if profile.get("size"):
                summary.append(f"{profile['size']} px")
            if profile.get("rate"):
                summary.append(f"{profile['rate']/1000:g} Mbps")
            if profile.get("fps"):
                summary.append(f"{profile['fps']} fps")
            if not summary:
                summary.append("Custom stream")
            box.addWidget(label("  ·  ".join(summary), "color:#68dcce;font-size:12px"))
        controls = QHBoxLayout()
        box.addLayout(controls)
        reconnect = bool(endpoint(serial)) and state in ("disconnected", "offline")
        caption = "Open session" if ready else "Reconnect" if reconnect else {
            "unauthorized": "Approve on device",
            "disconnected": "Waiting for ADB",
        }.get(state, "Check device")
        if reconnect and serial not in self.saved:
            caption = "Connect"
        if ("connect", serial) in self.jobs:
            caption = "Connecting…"
        action = button("In session" if running else caption,
                        lambda: self.connect_device(serial) if reconnect else self.mirror(serial),
                        ready and not running)
        action.setEnabled((ready or reconnect) and not running and ("connect", serial) not in self.jobs)
        controls.addWidget(action, 1)
        controls.addWidget(button("Edit", lambda: self.edit(serial)))
        if ready and not endpoint(serial) and "._adb" not in serial and not serial.startswith("emulator-"):
            switch = button("Switch to Wi-Fi", lambda: self.switch_wifi(serial))
            switch.setEnabled(not running and ("wifi", serial) not in self.jobs)
            box.addWidget(switch)
        return tile

    def closeEvent(self, event):
        if any(key[0] == "mirror" for key in self.jobs):
            QMessageBox.information(self, "Active sessions", "Close your scrcpy windows first.")
            event.ignore()
            return
        self.timer.stop()
        for proc in list(self.jobs.values()):
            proc.blockSignals(True)
            proc.kill()
            proc.waitForFinished(1000)
        super().closeEvent(event)


STYLE = """
QWidget { background:#101620; color:#eef4ff; font:14px "Segoe UI"; }
QScrollArea { border:none }
QFrame#tile { background:#192331; border:1px solid #2b394c; border-radius:16px }
QFrame#tile:hover { border-color:#4c7184 }
QLabel { background:transparent }
QSpinBox { padding:5px; background:#253347; border:1px solid #34465f; border-radius:5px }
QPushButton,QLineEdit,QComboBox { padding:9px 13px; border-radius:8px;
 background:#253347; border:1px solid #34465f }
QLineEdit { background:#161f2c; selection-background-color:#26796f }
QLineEdit:focus,QPushButton:focus { border-color:#67dccb }
QPushButton:hover { background:#364d66 }
QPushButton#primary { background:#68dcce; color:#062621; font-weight:600; border:none }
QPushButton#primary:hover { background:#93f0e4 }
QPushButton:disabled { color:#a1b2c9; background:#202c3c }
"""

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Launcher()
    window.show()
    sys.exit(app.exec())
