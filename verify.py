#!/usr/bin/env python3
"""Check a hanger before you print it.

1. Model check: rasterise the relief STL top-down (as a camera would see white
   plate + black relief), decode the QR and compare with the expected payload.

       python verify.py wifi_hanger_relief.stl "WIFI:T:WPA;S:...;P:...;;" [preview.png]

2. Slice check (--gcode): the slicer can silently drop thin features, such as the
   strokes of a letter, and the STL still looks perfect. Give it the sliced G-code
   (or a Bambu/Orca .gcode.3mf) and it rasterises what the relief filament will
   actually lay down, decodes the QR from that, and compares every letter of the
   title, SSID and password against the model. A letter with ink missing is
   reported by line and position.

       python verify.py wifi_hanger_relief.stl "WIFI:T:WPA;S:...;P:...;;" preview.png \\
           --gcode wifi_hanger.gcode [--relief-tool 1] [--title WiFi]

   The letter check assumes the default pixel-font text (--text-style block).

Needs: pip install opencv-python-headless pillow numpy
"""
import argparse
import re
import struct
import sys
import zipfile

import cv2
import numpy as np
from PIL import Image, ImageDraw

PPM = 12            # raster pixels per mm
PAD_MM = 8
LINE_GAP_MM = 2.0   # ink rows closer than this belong to the same text line
MIN_COVER = 0.80    # a letter with less of its model ink under the slice is reported as damaged
EXTRUSION_W = 0.45  # mm, drawn width of one extrusion line when rasterising G-code


# --------------------------------------------------------------------------
# Model (STL)
# --------------------------------------------------------------------------

def read_tris(path):
    d = open(path, 'rb').read()
    n = struct.unpack('<I', d[80:84])[0]
    return [struct.unpack('<9f', d[84 + i * 50 + 12: 84 + i * 50 + 48]) for i in range(n)]


class Canvas:
    """A top-down raster. Pixel (col, row) <-> mm (x, y) with y up."""

    def __init__(self, x0, y1, w, h, ppm=PPM):
        self.x0, self.y1, self.ppm = x0, y1, ppm
        self.img = Image.new('L', (w, h), 255)
        self.draw = ImageDraw.Draw(self.img)

    def px(self, x, y):
        return (x - self.x0) * self.ppm, (self.y1 - y) * self.ppm

    def mm(self, col, row):
        return self.x0 + col / self.ppm, self.y1 - row / self.ppm

    @property
    def ink(self):
        return np.array(self.img) < 128


def model_canvas(tris):
    xs = [t[i] for t in tris for i in (0, 3, 6)]
    ys = [t[i] for t in tris for i in (1, 4, 7)]
    x0, y1 = min(xs) - PAD_MM, max(ys) + PAD_MM
    w = int((max(xs) + PAD_MM - x0) * PPM)
    h = int((y1 - (min(ys) - PAD_MM)) * PPM)
    c = Canvas(x0, y1, w, h)
    for t in tris:
        if min(t[2], t[5], t[8]) < 1.0:       # only the raised tops matter; side walls collapse anyway
            continue
        if not (t[2] == t[5] == t[8]):          # top faces are horizontal
            continue
        c.draw.polygon([c.px(t[i], t[i + 1]) for i in (0, 3, 6)], fill=0)
    zs = [t[i] for t in tris for i in (2, 5, 8)]
    return c, (min(zs), max(zs))


# --------------------------------------------------------------------------
# Slice (G-code)
# --------------------------------------------------------------------------

def read_gcode_text(path):
    if path.lower().endswith('.3mf'):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith('.gcode')]
            if not names:
                raise SystemExit(f'no .gcode inside {path}')
            return z.read(names[0]).decode('utf-8', 'replace')
    return open(path, encoding='utf-8', errors='replace').read()


def gcode_segments(text, z_range, relief_tool=1):
    """Extrusion segments (x0, y0, x1, y1) laid down by the relief tool in the relief layers.

    Tracks T<n>, absolute/relative XY and E, and Z. Skips wipe/prime tower moves (comment
    ;TYPE:...). Arcs (G2/G3) are approximated by their chord. If the file never selects a
    tool, every extrusion in the relief layers counts."""
    z_lo, z_hi = z_range
    segs = []
    x = y = z = e = 0.0
    abs_xy, rel_e, tool, saw_tool, skip = True, False, 0, False, False
    for raw in text.splitlines():
        line = raw.split(';', 1)[0].strip()
        if raw.startswith(';TYPE:') or raw.startswith('; FEATURE:'):
            skip = bool(re.search(r'wipe tower|prime tower', raw, re.I))
        if not line:
            continue
        m = re.match(r'T(\d+)\b', line)
        if m:
            tool, saw_tool = int(m.group(1)), True
            continue
        w = line.split()
        cmd = w[0].upper()
        if cmd == 'G90':
            abs_xy = True
        elif cmd == 'G91':
            abs_xy = False
        elif cmd == 'M82':
            rel_e = False
        elif cmd == 'M83':
            rel_e = True
        elif cmd == 'G92':
            for tok in w[1:]:
                if tok[0].upper() == 'E':
                    e = float(tok[1:])
        elif cmd in ('G0', 'G1', 'G2', 'G3'):
            vals = {tok[0].upper(): float(tok[1:]) for tok in w[1:] if len(tok) > 1 and tok[0].upper() in 'XYZE'}
            nx = (x + vals['X'] if not abs_xy else vals['X']) if 'X' in vals else x
            ny = (y + vals['Y'] if not abs_xy else vals['Y']) if 'Y' in vals else y
            if 'Z' in vals:
                z = z + vals['Z'] if not abs_xy else vals['Z']
            extruded = False
            if 'E' in vals:
                extruded = vals['E'] > 0 if rel_e else vals['E'] > e + 1e-9
                e = e + vals['E'] if rel_e else vals['E']
            if extruded and (nx, ny) != (x, y) and z_lo < z <= z_hi + 1e-6 and not skip \
                    and (not saw_tool or tool == relief_tool):
                segs.append((x, y, nx, ny))
            x, y = nx, ny
    return segs


def slice_canvas_like(model, segs, centre_mm):
    """Draw the G-code segments onto a canvas shaped like the model's, shifted so the QR
    symbol sits on the model's QR centre (bed position does not matter)."""
    xs = [p for s in segs for p in (s[0], s[2])]
    ys = [p for s in segs for p in (s[1], s[3])]
    # first pass in own coordinates to find the QR band centre
    x0, y1 = min(xs) - PAD_MM, max(ys) + PAD_MM
    w, h = int((max(xs) + PAD_MM - x0) * PPM), int((y1 - (min(ys) - PAD_MM)) * PPM)
    own = Canvas(x0, y1, w, h)
    for sx, sy, ex, ey in segs:
        own.draw.line([own.px(sx, sy), own.px(ex, ey)], fill=0, width=max(1, round(EXTRUSION_W * PPM)))
    bands = line_bands(own.ink)
    qr = qr_band(bands)
    if qr is None:
        return None, own
    c0, c1 = qr['cols']
    r0, r1 = qr['rows']
    cx, cy = own.mm((c0 + c1) / 2, (r0 + r1) / 2)
    tx, ty = centre_mm[0] - cx, centre_mm[1] - cy
    out = Canvas(model.x0, model.y1, model.img.width, model.img.height)
    for sx, sy, ex, ey in segs:
        out.draw.line([out.px(sx + tx, sy + ty), out.px(ex + tx, ey + ty)], fill=0,
                      width=max(1, round(EXTRUSION_W * PPM)))
    return out, own


# --------------------------------------------------------------------------
# Reading the layout
# --------------------------------------------------------------------------

def line_bands(ink):
    """Horizontal bands of ink, top to bottom: dicts with rows=(r0, r1), cols=(c0, c1) (inclusive)."""
    rows = np.where(ink.any(axis=1))[0]
    if not len(rows):
        return []
    gap = LINE_GAP_MM * PPM
    bands, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > gap:
            bands.append((start, prev))
            start = r
        prev = r
    bands.append((start, prev))
    out = []
    for r0, r1 in bands:
        cols = np.where(ink[r0:r1 + 1].any(axis=0))[0]
        out.append(dict(rows=(int(r0), int(r1)), cols=(int(cols[0]), int(cols[-1]))))
    return out


def qr_band(bands):
    return max(bands, key=lambda b: b['rows'][1] - b['rows'][0]) if bands else None


def min_run(ink_band):
    """Shortest horizontal run of ink: one pixel-font cell wide, in raster pixels."""
    best = None
    for row in ink_band[::3]:
        d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        for s, e in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
            if best is None or e - s < best:
                best = e - s
    return best


def parse_payload(payload):
    """(ssid, password or None) from WIFI:T:...;S:...;P:...;;"""
    def field(key):
        m = re.search(r'(?:^WIFI:|;)' + key + r':((?:\\.|[^;\\])*)', payload)
        return re.sub(r'\\(.)', r'\1', m.group(1)) if m else None
    return field('S'), field('P')


def glyph_cells(model_ink, bands, qr, expected):
    """For every expected text line, the (char, col0, col1, row0, row1) cell of each letter in model pixels.

    Lines above the QR band are the title, below it the SSID then the password."""
    above = [b for b in bands if b['rows'][1] < qr['rows'][0]]
    below = [b for b in bands if b['rows'][0] > qr['rows'][1]]
    found = above + below
    if len(found) != len(expected):
        raise SystemExit(f'model has {len(found)} text lines, expected {len(expected)} (title/SSID/password)')
    out = []
    for (label, txt), b in zip(expected, found):
        r0, r1 = b['rows']
        px = min_run(model_ink[r0:r1 + 1])
        c0, c1 = b['cols']
        # lines are centred on the plate; the pixel text is (6n-1) cells wide
        width = (6 * len(txt) - 1) * px
        centre = (c0 + c1) / 2
        left = centre - width / 2
        cells = [(ch, int(round(left + i * 6 * px)), int(round(left + (i * 6 + 5) * px)), r0, r1)
                 for i, ch in enumerate(txt)]
        out.append((label, txt, cells))
    return out


def damaged_letters(model_ink, slice_ink, cell_lines):
    k = np.ones((3, 3), np.uint8)
    grown = cv2.dilate(slice_ink.astype(np.uint8), k).astype(bool)   # tolerate a pixel of misalignment
    problems = []
    for label, txt, cells in cell_lines:
        for i, (ch, c0, c1, r0, r1) in enumerate(cells):
            want = model_ink[r0:r1 + 1, c0:c1 + 1]
            if not want.any():
                continue                                   # a space
            got = grown[r0:r1 + 1, c0:c1 + 1] & want
            cover = got.sum() / want.sum()
            if cover < MIN_COVER:
                problems.append((label, i + 1, ch, cover))
    return problems


def decode_qr(ink):
    # A rasterised slice is a set of thin extrusion lines, so solid modules come out
    # peppered with pinholes that stop OpenCV decoding. The printed plate is fused,
    # so if the raw raster fails, close the pinholes (3 px) and try again.
    detector = cv2.QRCodeDetector()
    got = ''
    for close in (0, 3, 5):
        m = ink.astype(np.uint8)
        if close:
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((close, close), np.uint8))
        img = np.where(m > 0, 0, 255).astype(np.uint8)
        img = cv2.copyMakeBorder(img, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
        got, _, _ = detector.detectAndDecode(img)
        if got:
            break
    return got


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description='Round-trip check of a Wi-Fi hanger model, and optionally its slice')
    ap.add_argument('stl')
    ap.add_argument('expected', help='expected QR payload, WIFI:T:WPA;S:...;P:...;;')
    ap.add_argument('preview', nargs='?', default='preview.png')
    ap.add_argument('--gcode', help='sliced G-code (or .gcode.3mf) to check against the model')
    ap.add_argument('--relief-tool', type=int, default=1, help='T number of the relief filament in the G-code (default T1)')
    ap.add_argument('--title', default='WiFi', help='title line on the plate')
    a = ap.parse_args(argv)

    tris = read_tris(a.stl)
    model, zr = model_canvas(tris)
    model.img.save(a.preview)
    status = 0

    got = decode_qr(model.ink)
    print('model QR:', 'MATCH' if got == a.expected else f'MISMATCH ({got!r})')
    status |= got != a.expected

    if not a.gcode:
        return int(status)

    ssid, pw = parse_payload(a.expected)
    expected = [('title', a.title), ('ssid', ssid)] + ([('password', pw)] if pw else [])
    mink = model.ink
    bands = line_bands(mink)
    qr = qr_band(bands)
    centre = model.mm((qr['cols'][0] + qr['cols'][1]) / 2, (qr['rows'][0] + qr['rows'][1]) / 2)

    segs = gcode_segments(read_gcode_text(a.gcode), zr, a.relief_tool)
    if not segs:
        print(f'slice: no relief extrusions found for T{a.relief_tool} between z={zr[0]:.1f} and {zr[1]:.1f}; wrong tool number?')
        return 1
    sl, _ = slice_canvas_like(model, segs, centre)
    if sl is None:
        print('slice: could not find the QR code in the sliced relief')
        return 1
    stem = a.preview.rsplit('.', 1)[0]
    sl.img.save(stem + '_slice.png')

    got = decode_qr(sl.ink)
    print('slice QR:', 'MATCH' if got == a.expected else f'MISMATCH ({got!r})')
    status |= got != a.expected

    problems = damaged_letters(mink, sl.ink, glyph_cells(mink, bands, qr, expected))
    if problems:
        for label, pos, ch, cover in problems:
            print(f'slice text: {label} character {pos} {ch!r} is missing {100 * (1 - cover):.0f}% of its ink')
        print(f'slice text: DAMAGED ({len(problems)} letters). Preview of what will print: {stem}_slice.png')
        status = 1
    else:
        print('slice text: OK (every letter of the title, SSID and password is there)')
    return int(status)


if __name__ == '__main__':
    sys.exit(main())
