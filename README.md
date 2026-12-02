# wifi-hanger

Print a little hanger with a **Wi-Fi QR code** for guests, plus the network name and
password in plain letters for anyone who needs to type them in. Two colours, one 3MF,
no paid lithophane software.

For trusted visitors on your main network (family, friends, holiday cabin). If you
want strangers on Wi-Fi, use a guest network instead: anyone who sees the plate has the password.

```
pip install -r requirements.txt
python wifi_hanger.py --ssid "MyNetwork" --password "hunter2hunter2"
```

Leave out `--password` to be prompted (or set `WIFI_PASSWORD`) so it stays out of your shell history.

Outputs `wifi_hanger.3mf` (one object, two parts tied to filament slots 1 and 2) and
`wifi_hanger_base.stl` / `wifi_hanger_relief.stl` if you'd rather assign colours by hand.

Options: `--security WPA|WEP|nopass`, `--hidden`, `--title`, `--width`, `--qr-size`,
`--ecc L|M|Q|H`, `--base-extruder N`, `--relief-extruder N`, `--font`, `--mono-font`.

## How it prints

- 80 mm wide plate, 2.0 mm base (light colour), 0.8 mm raised relief (dark colour) = 4 layers at 0.2.
- Dark on light, with a 4-module quiet zone, which is what phone cameras like best.
- The QR is the standard `WIFI:T:WPA;S:...;P:...;;` string that iPhone and Android cameras join directly.
- Text is bold and shrinks to fit long SSIDs and passwords (monospace, so `0/O` and `l/1` are distinguishable).

## Check before you print

```
python verify.py wifi_hanger_relief.stl "WIFI:T:WPA;S:MyNetwork;P:hunter2hunter2;;" preview.png
```

Rasterises the relief top-down and decodes the QR with OpenCV. Prints `MATCH` if a scanner would read it.

## Privacy

The generated files contain your password. `.gitignore` excludes `*.3mf` and `*.stl`. Check before you push or share a model.

MIT licence.
