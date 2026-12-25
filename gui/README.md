# scrcpy Devices

![Example device cards with sample devices](preview.png)

An optional Qt 6 launcher. Install Python 3.10+, scrcpy and Android SDK
Platform Tools. From the repository root run

```sh
python -m pip install "PySide6>=6.6,<7"
python gui/launcher.py
```

Set the SCRCPY and ADB environment variables to executable paths if needed.
Otherwise the launcher looks beside the script, in the repository root and
then on PATH. You can also copy launcher.py into an extracted Windows release.

## Using devices

- For USB, enable USB debugging and approve the computer on Android.
- For Android 11+ wireless debugging, use **Pair device** once with the
  address and code from **Pair device with pairing code**. ADB manages trust.
  The launcher sends the code through standard input and does not save it.
- If ADB does not discover the paired device, use **Connect** with the IPv4
  address and port on the main Wireless debugging screen. The pairing port
  is separate. Use **Reconnect** for a saved address. If the port changes,
  edit the disconnected card or enter the new address. Pair again only if
  Android no longer trusts this computer.
- **Open session** runs scrcpy with the card's exact ADB serial. Multiple
  windows can run together. Close those windows before closing the launcher.
- **Edit** changes the name and icon. **Forget** removes a disconnected card
  locally without revoking Android pairing. QSettings stores names, models,
  icons and serials locally. USB, mDNS and IP connections have different
  serials and can appear separately even for the same phone.

Run `python -m unittest discover -s gui` from the repository root to test
with simulated devices.
