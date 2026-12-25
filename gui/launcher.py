"""Optional Qt 6 device launcher for scrcpy."""
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPen, QColor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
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
        self.columns = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        header = QHBoxLayout()
        root.addLayout(header)
        header.addWidget(label("scrcpy", "font-size:24px;font-weight:700;color:#69dfcf"))
        header.addStretch()
        header.addWidget(button("Refresh", self.scan))
        header.addWidget(button("Pair device", self.pair))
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
            if key[0] != "scan":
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
            proc.started.connect(lambda: proc.write((secret + "\n").encode()))
        if key[0] != "mirror":
            timeout = QTimer(proc)
            timeout.setSingleShot(True)
            timeout.timeout.connect(proc.kill)
            timeout.start(30000)
        proc.start(program, args)
        if key[0] != "scan":
            self.draw()

    def scan(self):
        self.run(("scan", ""), self.adb, ["devices", "-l"], self.scanned)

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
        for serial, (state, model) in current.items():
            if state == "device":
                entry = self.saved.setdefault(serial, {})
                if model:
                    entry["model"] = model
        self.save()

    def save(self):
        self.settings.setValue("devices", json.dumps(self.saved))
        self.draw()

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
                                    " Check the current connection port on Android.")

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
            self.notice.setText("Pairing…")

            def paired(ok, output):
                if ok and "Successfully paired" in output:
                    self.notice.setText("Paired. If the device does not appear, enter the connection address from Wireless debugging.")
                else:
                    self.notice.setText(output[-240:] or "Pairing failed. Try a fresh pairing code.")

            self.run(("pair", target), self.adb, ["pair", target], paired, code.text())
        dialog.deleteLater()

    def mirror(self, serial):
        if self.live.get(serial, ("",))[0] != "device":
            return
        self.notice.clear()

        def ended(ok, output):
            if not ok:
                self.notice.setText(f"{serial} • " + (output[-350:] or "Session ended unexpectedly."))

        self.run(("mirror", serial), self.client, ["--serial", serial], ended)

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
        address = QLineEdit(serial)
        if endpoint(serial) and serial not in self.live:
            form.addRow("Connection address", address)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                   QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        form.addRow(actions)
        if serial not in self.live:
            forget = actions.addButton("Forget", QDialogButtonBox.ButtonRole.DestructiveRole)
            forget.clicked.connect(lambda: dialog.done(2))
        result = dialog.exec()
        target = address.text().strip()
        if result == 2:
            self.saved.pop(serial, None)
        elif result == 1:
            if target != serial:
                if not endpoint(target) or target in self.saved:
                    self.notice.setText("Use a valid IPv4 address and port that is not already saved.")
                    return
                self.saved.pop(serial, None)
            self.saved[target] = dict(entry, name=name.text().strip(), kind=kind.currentText())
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
        serials = list(dict.fromkeys([*self.live, *self.saved]))
        if not serials:
            self.grid.addWidget(label("Connect a USB device with USB debugging enabled, or pair over Wi-Fi.",
                                      "color:#a5b7cb;padding:16px 0"), 0, 0, 1, self.columns)
        for i, serial in enumerate(serials):
            self.grid.addWidget(self.card(serial), i//self.columns, i%self.columns)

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
        controls = QHBoxLayout()
        box.addLayout(controls)
        reconnect = bool(endpoint(serial)) and state in ("disconnected", "offline")
        caption = "Open session" if ready else "Reconnect" if reconnect else {
            "unauthorized": "Approve on device",
            "disconnected": "Waiting for ADB",
        }.get(state, "Check device")
        action = button("In session" if running else caption,
                        lambda: self.connect_device(serial) if reconnect else self.mirror(serial),
                        ready and not running)
        action.setEnabled((ready or reconnect) and not running and ("connect", serial) not in self.jobs)
        controls.addWidget(action, 1)
        controls.addWidget(button("Edit", lambda: self.edit(serial)))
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
