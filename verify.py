#!/usr/bin/env python3
"""Round-trip check: rasterise the relief STL top-down (as a camera would see
white plate + black relief), decode the QR, compare with the expected payload,
and write a preview PNG.

    python verify.py wifi_hanger_relief.stl "WIFI:T:WPA;S:...;P:...;;" [preview.png]

Needs: pip install opencv-python-headless pillow numpy
"""
import struct
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw


def read_tris(path):
    d = open(path, 'rb').read()
    n = struct.unpack('<I', d[80:84])[0]
    return [struct.unpack('<9f', d[84 + i * 50 + 12: 84 + i * 50 + 48]) for i in range(n)]


def main(stl, expected, out='preview.png', ppm=12):
    tris = read_tris(stl)
    xs = [t[i] for t in tris for i in (0, 3, 6)]
    ys = [t[i] for t in tris for i in (1, 4, 7)]
    pad = 8
    x0, y1 = min(xs) - pad, max(ys) + pad
    w, h = int((max(xs) + pad - x0) * ppm), int((y1 - (min(ys) - pad)) * ppm)
    img = Image.new('L', (w, h), 255)
    dr = ImageDraw.Draw(img)
    for t in tris:
        if min(t[2], t[5], t[8]) < 1.0:       # only the raised tops matter; side walls collapse anyway
            continue
        if not (t[2] == t[5] == t[8]):          # top faces are horizontal
            continue
        dr.polygon([((t[i] - x0) * ppm, (y1 - t[i + 1]) * ppm) for i in (0, 3, 6)], fill=0)
    img.save(out)
    got, _, _ = cv2.QRCodeDetector().detectAndDecode(np.array(img))
    ok = got == expected
    print('decoded:', 'MATCH' if ok else f'MISMATCH ({got!r})')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:4]))
