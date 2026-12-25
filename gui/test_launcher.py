import json
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtTest import QTest
from launcher import QApplication, Launcher, QSettings, devices, endpoint


LIST = """List of devices attached
usb1                device product:test model:Pixel_9 transport_id:1
10.0.0.1:34567\tdevice model:Tablet
usb2 unauthorized
usb3 offline
"""


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_parse(self):
        result = devices("* daemon started successfully\n" + LIST)
        self.assertEqual(len(result), 4)
        self.assertEqual(result["usb1"], ("device", "Pixel 9"))
        self.assertEqual(result["usb3"][0], "offline")

    def test_address(self):
        for invalid in ["-s", "192.168.1.1", "1.1.1.1:65536", "1.1.1.1:0"]:
            self.assertIsNone(endpoint(invalid))
        self.assertEqual(endpoint(" 10.0.0.1:34567 "), "10.0.0.1:34567")

    def test_qr_and_port_changes(self):
        from unittest.mock import Mock
        from launcher import pairing_image
        self.assertFalse(pairing_image("studio-test", "one-time").isNull())
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/qr.ini", QSettings.Format.IniFormat)
        ):
            w = Launcher()
            w.run = Mock()
            w.qr = ("studio-test", "one-time", Mock(), Mock())
            w.discovered(True, "other _adb-tls-pairing._tcp 10.0.0.1:30001")
            w.run.assert_not_called()
            w.discovered(True, "studio-test _adb-tls-pairing._tcp 10.0.0.2:30002")
            args = w.run.call_args.args
            self.assertEqual(args[2], ["pair", "10.0.0.2:30002"])
            self.assertEqual(args[4], "one-time")
            args[3](True, "Successfully paired to 10.0.0.2:30002")
            w.discovered(True, "adb-A _adb._tcp 10.0.0.2:5555")
            self.assertEqual(w.run.call_count, 1)
            w.discovered(True, "adb-B _adb-tls-connect._tcp 10.0.0.2:31000")
            self.assertEqual(w.run.call_args.args[2], ["connect", "10.0.0.2:31000"])
            w.saved["10.0.0.2:31000"] = {"name": "Desk"}
            w.draw()
            w.discovered(True, "adb-B _adb-tls-connect._tcp 10.0.0.2:32000")
            self.assertEqual(w.saved["10.0.0.2:32000"]["name"], "Desk")
            self.assertNotIn("10.0.0.2:31000", w.saved)
            w.close()

    def test_direct_lookup(self):
        from launcher import resolve_pairing, SimpleQueue, threading
        results = SimpleQueue()
        with patch("launcher.Zeroconf") as zc:
            resolve = zc.return_value.__enter__.return_value.get_service_info
            resolve.return_value.parsed_addresses.return_value = ["10.0.0.5"]
            resolve.return_value.port = 36999
            resolve_pairing("studio-test", threading.Event(), results)
            self.assertEqual(resolve.call_args.args[1], "studio-test._adb-tls-pairing._tcp.local.")
            self.assertEqual(results.get_nowait(), "10.0.0.5:36999")

    def test_forget_survives_discovery(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/hidden.ini", QSettings.Format.IniFormat)
        ):
            w = Launcher()
            w.discovered(True, "adb-A _adb-tls-connect._tcp 10.0.0.2:32000")
            w.forget_device("10.0.0.2:32000")
            self.assertEqual(w.device_keys(), [])
            w.close()
            w = Launcher()
            w.discovered(True, "adb-A _adb-tls-connect._tcp 10.0.0.2:34000")
            self.assertEqual(w.device_keys(), [])
            w.restore_devices()
            self.assertEqual(w.device_keys(), ["10.0.0.2:34000"])
            w.close()

    def test_switch_wifi(self):
        from launcher import wireless_target, services
        addresses = "30: wlan0 inet 10.0.0.3/24"
        records = """adb-one-xyz _adb-tls-connect._tcp 10.0.0.3:39999
adb-one-xxx _adb._tcp 10.0.0.3:5555
adb-two-xyz _adb-tls-connect._tcp 10.0.0.4:32222"""
        self.assertIsNone(wireless_target("two", addresses, services(records)))
        self.assertIsNone(wireless_target("one", addresses, services(records +
                          "\nadb-one-abc _adb-tls-connect._tcp 10.0.0.3:33333")))
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/wifi.ini", QSettings.Format.IniFormat)
        ):
            w = Launcher()
            calls = []
            replies = iter([addresses, records, "connected to 10.0.0.3:39999", "one"])

            def simulate(key, program, args, done):
                calls.append(args)
                done(True, next(replies))

            w.run = simulate
            w.switch_wifi("one")
            self.assertEqual(calls[0][:2], ["-s", "one"])
            self.assertEqual(calls[2], ["connect", "10.0.0.3:39999"])
            self.assertEqual(calls[3][:2], ["-s", "10.0.0.3:39999"])
            self.assertIn("Wi-Fi verified", w.notice.text())
            w.close()

    def test_autojoin(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/auto.ini", QSettings.Format.IniFormat)
        ):
            w = Launcher()
            w.run = Mock()
            service = "adb-A._adb-tls-connect._tcp"
            w.discovered(True, "adb-A _adb-tls-connect._tcp 10.0.0.2:32000")
            w.run.assert_not_called()
            w.scanned(True, "List of devices attached\n10.0.0.2:32000 device model:Phone")
            self.assertTrue(w.autojoin[service])
            w.close()
            w = Launcher()
            w.run = Mock()
            records = """adb-A _adb-tls-connect._tcp 10.0.0.5:33000
adb-B _adb-tls-connect._tcp 10.0.0.2:32000
adb-C _adb._tcp 10.0.0.3:5555"""
            w.discovered(True, records)
            w.discovered(True, records)
            self.assertEqual(w.run.call_count, 1)
            self.assertEqual(w.run.call_args.args[2], ["connect", "10.0.0.5:33000"])
            w.discovered(True, records.replace("33000", "34000"))
            self.assertEqual(w.run.call_count, 2)
            w.set_autojoin(service, False)
            w.discovered(True, records)
            self.assertEqual(w.run.call_count, 2)
            w.forget_device("10.0.0.5:33000")
            self.assertNotIn(service, w.autojoin)
            w.close()

    def test_stream_settings(self):
        from unittest.mock import Mock
        from launcher import QFormLayout, StreamControls, PRESETS, stream_args
        layout = QFormLayout()
        fields = StreamControls(layout, {})
        fields.choose(1)
        self.assertEqual(fields.values(), PRESETS["TV · 360p"])
        fields.fields["fps"].setValue(24)
        self.assertEqual(fields.preset.currentText(), "Custom")
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/stream.ini", QSettings.Format.IniFormat)
        ):
            w = Launcher()
            w.saved["10.0.0.2:32000"] = {"stream": fields.values(), "service": "adb-A._adb-tls-connect._tcp"}
            w.save()
            w.close()
            w = Launcher()
            w.run = Mock()
            w.discovered(True, "adb-A _adb-tls-connect._tcp 10.0.0.2:34000")
            w.live = {"10.0.0.2:34000": ("device", "TV"), "usb1": ("device", "Phone")}
            w.mirror("10.0.0.2:34000")
            self.assertEqual(w.run.call_args.args[2], ["--serial", "10.0.0.2:34000",
                "--max-size=640", "--video-bit-rate=1000K", "--max-fps=24",
                "--video-codec=h264", "--no-audio"])
            w.mirror("usb1")
            self.assertEqual(w.run.call_args.args[2], ["--serial", "usb1"])
            fields.choose(0)
            self.assertEqual(stream_args(fields.values()), [])
            w.close()

    def test_sessions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Launcher, "scan"), patch(
            "launcher.QSettings", return_value=QSettings(folder + "/test.ini", QSettings.Format.IniFormat)
        ):
            window = Launcher()
            window.scanned(True, LIST)
            window.saved["usb1"]["name"] = "Desk"
            window.save()
            replies = {}
            run = window.run

            def simulate(key, program, args, done):
                script = "import sys,json,time;time.sleep(.1);print(json.dumps(sys.argv[1:]))"
                run(key, sys.executable, ["-c", script, *args],
                    lambda ok, output: replies.update({key[1]: output}))

            window.run = simulate
            for serial in [*window.live, "usb1"]:
                window.mirror(serial)
            self.assertEqual(len(window.jobs), 2)
            for _ in range(200):
                if not window.jobs:
                    break
                QTest.qWait(20)
            self.assertEqual(set(replies), {"usb1", "10.0.0.1:34567"})
            for serial, output in replies.items():
                self.assertEqual(json.loads(output), ["--serial", serial])
            window.close()
            reopened = Launcher()
            self.assertEqual(reopened.saved["usb1"]["name"], "Desk")
            reopened.close()


if __name__ == "__main__":
    unittest.main()
