# scrcpy Devices

![Example device cards with sample devices](preview.png)

An optional Qt 6 launcher. Install Python 3.10+, scrcpy and Android SDK
Platform Tools. From the repository root run

```sh
python -m pip install "PySide6>=6.6,<7" "segno>=1.6,<2" "zeroconf>=0.88,<1"
python gui/launcher.py
```

Set the SCRCPY and ADB environment variables to executable paths if needed.
Otherwise the launcher looks beside the script, in the repository root and
then on PATH. You can also copy launcher.py into an extracted Windows release.

## Per-device streaming settings

Choose **Edit → Streaming** on a card. Save a preset or adjust the longest
edge, video bitrate, frame rate, codec and audio forwarding individually.
Changes apply when you next open a session. Select **scrcpy defaults** to reset.
Zero restores the default for a numeric field. The longest edge preserves
aspect ratio, so a 640 px cap gives 640 × 360 on a 16:9 TV.

| Preset | Longest edge | Video bitrate | FPS cap | Audio |
| --- | ---: | ---: | ---: | --- |
| TV · 360p | 640 px | 1 Mbps | 20 | Off |
| Balanced · 720p | 1280 px | 4 Mbps | 30 | Default |
| High quality · 1080p | 1920 px | 8 Mbps | 60 | Default |

![Streaming preferences](settings.png)

## Automatic Wi-Fi reconnection

Keep the launcher running or reopen it after a reboot. Once an encrypted
ADB device has been online, the launcher remembers its advertised service
name and connects to the current IPv4 address and port. It checks every
four seconds and backs off to two minutes after repeated failures. A changed
endpoint is tried immediately on discovery. Android must still trust this PC
and advertise Wireless debugging on the same network. Mirroring remains manual.

Use **Edit** on a remembered Wi-Fi card to turn off automatic reconnection
for that device. **Forget** removes its preference. The launcher never
automatically connects to unknown services or legacy TCP devices.

## Using devices

- For USB, enable USB debugging and approve the computer on Android.
- With USB authorized, enable Wireless debugging and press **Switch to Wi-Fi**
  on the USB card before starting a session. The launcher matches the phone's
  serial and IPv4 address against encrypted ADB services. Once the wireless
  serial is verified, unplug USB and open the Wi-Fi card. If your device
  does not advertise a matching service or accept USB trust, use QR pairing.
  The button does not enable legacy TCP mode or transfer a running session.
- For Android 11+ wireless debugging, click **Pair with QR** and use
  **Pair device with QR code** on Android. Scan within two minutes. Keep the
  pairing screen open until pairing finishes. The launcher uses both ADB and direct Zeroconf lookup. Multicast DNS must work
  between the phone and computer. The launcher matches the temporary QR
  service name and looks up the separate TLS connection port after pairing.
- **Nearby** cards use advertised addresses. Press **Connect** or **Reconnect**
  to use the current port. Saved names follow the same advertised service
  when its port changes. Legacy TCP devices appear too, but the launcher
  never switches a phone into legacy mode.
- Alternatively use **Pair with code** with the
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
  locally without revoking Android pairing. Nearby devices stay hidden until you use **Show hidden devices** or they connect again. QSettings stores names, models,
  icons and serials locally. USB, mDNS and IP connections have different
  serials and can appear separately even for the same phone.

Run `python -m unittest discover -s gui` from the repository root to test
with simulated devices.
