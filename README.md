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

### Check the slice too

A slicer can silently drop thin features, such as the strokes of a letter, while the STL still looks
perfect. After slicing, give `verify.py` the G-code (or a Bambu/Orca `.gcode.3mf`):

```
python verify.py wifi_hanger_relief.stl "WIFI:T:WPA;S:MyNetwork;P:hunter2hunter2;;" preview.png \
    --gcode wifi_hanger.gcode --relief-tool 1 --title WiFi
```

It rasterises what the black filament will actually lay down (`--relief-tool` is the T number of
the relief filament, default `T1`; wipe/prime tower moves are ignored), decodes the QR from that, and checks
every letter of the title, SSID and password against the model. A damaged letter is named, for example
`password character 5 '3' is missing 100% of its ink`, and `preview_slice.png` shows what will print.
The letter check assumes the default pixel-font text. Arcs (G2/G3) are approximated by their chord.

Tests: `pip install pytest && pytest test_verify.py` (they use a synthetic slice, no slicer needed).

## Privacy

The generated files contain your password. `.gitignore` excludes `*.3mf` and `*.stl`. Check before you push or share a model.

MIT licence.
