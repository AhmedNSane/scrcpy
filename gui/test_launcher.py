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
