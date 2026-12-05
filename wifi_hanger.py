#!/usr/bin/env python3
"""wifi-hanger: a printable two-colour Wi-Fi QR hanger.

Makes a flat plate with a hanging hole, a scannable Wi-Fi QR code and the
network name + password in plain letters. Two colours (e.g. white base,
black relief) come out as one multi-material 3MF, so a toolchanger or AMS
prints it without a colour-change dance. No paid lithophane software needed.

    python wifi_hanger.py --ssid "MyNetwork" --password "hunter2hunter2"

Writes <out>.3mf (one object, two coloured parts) plus <out>_base.stl and
<out>_relief.stl for slicers that prefer separate files.

The password goes on the plate and into the QR code, nowhere else. It is
never logged, and never written to anything except the model files.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import zipfile
from dataclasses import dataclass, field

import segno
from build123d import (Face, Align, BuildPart, BuildSketch, Compound, Cylinder, FontStyle,
                       Locations, Mode, Pos, RectangleRounded, Text, extrude)

# --------------------------------------------------------------------------
# QR payload
# --------------------------------------------------------------------------


def _esc(s: str) -> str:
    """Escape the characters that are special in the WIFI: URI scheme."""
    for ch in ('\\', ';', ',', ':', '"'):
        s = s.replace(ch, '\\' + ch)
    return s


def wifi_payload(ssid: str, password: str, security: str = 'WPA', hidden: bool = False) -> str:
    """The de-facto standard Wi-Fi QR string understood by iOS and Android cameras."""
    sec = security.upper()
    if sec not in ('WPA', 'WEP', 'NOPASS'):
        raise ValueError('security must be WPA, WEP or nopass')
    t = 'nopass' if sec == 'NOPASS' else sec
    out = f'WIFI:T:{t};S:{_esc(ssid)};'
    if sec != 'NOPASS':
        out += f'P:{_esc(password)};'
    if hidden:
        out += 'H:true;'
    return out + ';'


# --------------------------------------------------------------------------
# Mesh helpers (plain triangle lists, so QR modules need no CAD booleans)
# --------------------------------------------------------------------------


@dataclass
class Mesh:
    verts: list = field(default_factory=list)
    tris: list = field(default_factory=list)

    def add_box(self, x0, y0, z0, x1, y1, z1):
        i = len(self.verts)
        self.verts += [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                       (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
        for a, b, c in [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                        (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]:
            self.tris.append((i + a, i + b, i + c))

    def add_shape(self, shape, dx=0.0, dy=0.0, dz=0.0, tol=0.02):
        """Tessellate a build123d shape into this mesh."""
        v, t = shape.tessellate(tol, 0.2)
        i = len(self.verts)
        self.verts += [(p.X + dx, p.Y + dy, p.Z + dz) for p in v]
        self.tris += [(i + a, i + b, i + c) for a, b, c in t]


def qr_runs(matrix):
    """Merge horizontal runs of dark modules into (row, col_start, col_end) rectangles."""
    runs = []
    for r, row in enumerate(matrix):
        c = 0
        while c < len(row):
            if row[c]:
                s = c
                while c < len(row) and row[c]:
                    c += 1
                runs.append((r, s, c))
            else:
                c += 1
    return runs


# --------------------------------------------------------------------------
# The plate
# --------------------------------------------------------------------------


@dataclass
class Params:
    ssid: str
    password: str
    security: str = 'WPA'
    hidden: bool = False
    title: str = 'WiFi'
    width: float = 80.0
    qr_size: float = 56.0        # side of the QR symbol itself, quiet zone not included
    base_h: float = 2.0          # white plate
    relief_h: float = 0.8        # black raised features (4 layers at 0.2)
    text_style: str = 'block'    # 'block' = pixel font from plain rectangles (slices like the QR); 'font' = real outline font
    text_px: float = 1.3         # block style: size of one pixel in mm (shrinks to fit the plate width)
    title_px: float = 1.6
    text_inset: float = 0.6      # font style only: how deep the text is sunk into the base
    corner_r: float = 6.0
    hole_d: float = 6.0
    ecc: str = 'M'               # QR error correction: L, M, Q, H
    font: str = 'Arial'
    mono_font: str = 'Menlo'
    label_size: float = 4.5
    text_size: float = 9.0
    title_size: float = 11.0


# A 5-wide pixel font. Rows are top to bottom in a 9-row cell: caps and digits
# fill rows 0-6, lowercase x-height is rows 2-6, descenders drop to rows 7-8.
# Each entry is (top_row, rows...), '#' = filled.
_PIXEL_FONT = {
    'A': (0, '.###.', '#...#', '#...#', '#####', '#...#', '#...#', '#...#'),
    'B': (0, '####.', '#...#', '#...#', '####.', '#...#', '#...#', '####.'),
    'C': (0, '.###.', '#...#', '#....', '#....', '#....', '#...#', '.###.'),
    'D': (0, '####.', '#...#', '#...#', '#...#', '#...#', '#...#', '####.'),
    'E': (0, '#####', '#....', '#....', '####.', '#....', '#....', '#####'),
    'F': (0, '#####', '#....', '#....', '####.', '#....', '#....', '#....'),
    'G': (0, '.###.', '#...#', '#....', '#.###', '#...#', '#...#', '.###.'),
    'H': (0, '#...#', '#...#', '#...#', '#####', '#...#', '#...#', '#...#'),
    'I': (0, '#####', '..#..', '..#..', '..#..', '..#..', '..#..', '#####'),
    'J': (0, '..###', '...#.', '...#.', '...#.', '...#.', '#..#.', '.##..'),
    'K': (0, '#...#', '#..#.', '#.#..', '##...', '#.#..', '#..#.', '#...#'),
    'L': (0, '#....', '#....', '#....', '#....', '#....', '#....', '#####'),
    'M': (0, '#...#', '##.##', '#.#.#', '#.#.#', '#...#', '#...#', '#...#'),
    'N': (0, '#...#', '##..#', '#.#.#', '#..##', '#...#', '#...#', '#...#'),
    'O': (0, '.###.', '#...#', '#...#', '#...#', '#...#', '#...#', '.###.'),
    'P': (0, '####.', '#...#', '#...#', '####.', '#....', '#....', '#....'),
    'Q': (0, '.###.', '#...#', '#...#', '#...#', '#.#.#', '#..#.', '.##.#'),
    'R': (0, '####.', '#...#', '#...#', '####.', '#.#..', '#..#.', '#...#'),
    'S': (0, '.####', '#....', '#....', '.###.', '....#', '....#', '####.'),
    'T': (0, '#####', '..#..', '..#..', '..#..', '..#..', '..#..', '..#..'),
    'U': (0, '#...#', '#...#', '#...#', '#...#', '#...#', '#...#', '.###.'),
    'V': (0, '#...#', '#...#', '#...#', '#...#', '#...#', '.#.#.', '..#..'),
    'W': (0, '#...#', '#...#', '#...#', '#.#.#', '#.#.#', '##.##', '#...#'),
    'X': (0, '#...#', '#...#', '.#.#.', '..#..', '.#.#.', '#...#', '#...#'),
    'Y': (0, '#...#', '#...#', '.#.#.', '..#..', '..#..', '..#..', '..#..'),
    'Z': (0, '#####', '....#', '...#.', '..#..', '.#...', '#....', '#####'),
    'a': (2, '.###.', '....#', '.####', '#...#', '.####'),
    'b': (0, '#....', '#....', '####.', '#...#', '#...#', '#...#', '####.'),
    'c': (2, '.###.', '#...#', '#....', '#...#', '.###.'),
    'd': (0, '....#', '....#', '.####', '#...#', '#...#', '#...#', '.####'),
    'e': (2, '.###.', '#...#', '#####', '#....', '.###.'),
    'f': (0, '..##.', '.#..#', '.#...', '###..', '.#...', '.#...', '.#...'),
    'g': (2, '.####', '#...#', '#...#', '#...#', '.####', '....#', '.###.'),
    'h': (0, '#....', '#....', '####.', '#...#', '#...#', '#...#', '#...#'),
    'i': (0, '..#..', '.....', '.##..', '..#..', '..#..', '..#..', '.###.'),
    'j': (0, '...#.', '.....', '..##.', '...#.', '...#.', '...#.', '...#.', '#..#.', '.##..'),
    'k': (0, '#....', '#....', '#..#.', '#.#..', '##...', '#.#..', '#..#.'),
    'l': (0, '.##..', '..#..', '..#..', '..#..', '..#..', '..#..', '.###.'),
    'm': (2, '##.#.', '#.#.#', '#.#.#', '#.#.#', '#.#.#'),
    'n': (2, '####.', '#...#', '#...#', '#...#', '#...#'),
    'o': (2, '.###.', '#...#', '#...#', '#...#', '.###.'),
    'p': (2, '####.', '#...#', '#...#', '#...#', '####.', '#....', '#....'),
    'q': (2, '.####', '#...#', '#...#', '#...#', '.####', '....#', '....#'),
    'r': (2, '#.##.', '##..#', '#....', '#....', '#....'),
    's': (2, '.####', '#....', '.###.', '....#', '####.'),
    't': (1, '.#...', '####.', '.#...', '.#...', '.#..#', '..##.'),
    'u': (2, '#...#', '#...#', '#...#', '#..##', '.##.#'),
    'v': (2, '#...#', '#...#', '#...#', '.#.#.', '..#..'),
    'w': (2, '#...#', '#.#.#', '#.#.#', '#.#.#', '.#.#.'),
    'x': (2, '#...#', '.#.#.', '..#..', '.#.#.', '#...#'),
    'y': (2, '#...#', '#...#', '#...#', '#...#', '.####', '....#', '.###.'),
    'z': (2, '#####', '...#.', '..#..', '.#...', '#####'),
    '0': (0, '.###.', '#...#', '#..##', '#.#.#', '##..#', '#...#', '.###.'),
    '1': (0, '..#..', '.##..', '..#..', '..#..', '..#..', '..#..', '.###.'),
    '2': (0, '.###.', '#...#', '....#', '...#.', '..#..', '.#...', '#####'),
    '3': (0, '####.', '....#', '....#', '.###.', '....#', '....#', '####.'),
    '4': (0, '...#.', '..##.', '.#.#.', '#..#.', '#####', '...#.', '...#.'),
    '5': (0, '#####', '#....', '####.', '....#', '....#', '#...#', '.###.'),
    '6': (0, '.###.', '#....', '#....', '####.', '#...#', '#...#', '.###.'),
    '7': (0, '#####', '....#', '...#.', '..#..', '.#...', '.#...', '.#...'),
    '8': (0, '.###.', '#...#', '#...#', '.###.', '#...#', '#...#', '.###.'),
    '9': (0, '.###.', '#...#', '#...#', '.####', '....#', '....#', '.###.'),
    ' ': (0, '.....'),
    '-': (3, '#####'),
    '_': (8, '#####'),
    '.': (6, '..#..'),
    ',': (6, '..#..', '.#...'),
    ':': (2, '..#..', '.....', '.....', '.....', '..#..'),
    '!': (0, '..#..', '..#..', '..#..', '..#..', '..#..', '.....', '..#..'),
    '+': (2, '..#..', '..#..', '#####', '..#..', '..#..'),
    '=': (3, '#####', '.....', '#####'),
    '/': (0, '....#', '....#', '...#.', '..#..', '.#...', '#....', '#....'),
}


def _bitmap(txt):
    """Pixel bitmap (list of rows of 0/1) for a line of text, blank rows trimmed.
    5 px glyphs with a 1 px gap."""
    rows = [[] for _ in range(9)]
    for i, ch in enumerate(txt):
        if ch not in _PIXEL_FONT:
            raise ValueError(f'character {i + 1} of a line has no pixel glyph; '
                             'use --text-style font for unusual characters')
        top, *g = _PIXEL_FONT[ch]
        for r in range(9):
            row = g[r - top] if 0 <= r - top < len(g) else '.....'
            rows[r] += [1 if c == '#' else 0 for c in row] + ([0] if i < len(txt) - 1 else [])
    used = [r for r in range(9) if any(rows[r])]
    return rows[used[0]:used[-1] + 1]


def _text(txt, size, font, max_w, bold=True):
    """Centred text solid, shrunk to fit max_w. Returns (shape, height)."""
    style = FontStyle.BOLD if bold else FontStyle.REGULAR
    for _ in range(20):
        t = Text(txt, size, font=font, font_style=style, align=(Align.CENTER, Align.CENTER))
        bb = t.bounding_box()
        if bb.size.X <= max_w or size < 3.0:
            return t, bb.size.Y
        size *= 0.93
    return t, bb.size.Y


def build(p: Params):
    """Return (base_mesh, relief_mesh, (width, height))."""
    qr = segno.make(wifi_payload(p.ssid, p.password, p.security, p.hidden),
                    error=p.ecc.lower(), micro=False)
    matrix = [list(row) for row in qr.matrix]
    n = len(matrix)
    mod = p.qr_size / n
    quiet = max(4 * mod, 4.0)          # white margin around the QR; scanners want ~4 modules
    inner_w = p.width - 2 * 6.0

    block = p.text_style == 'block'

    def spec(txt, size, px_max, font):
        """One text line: its height, plus either a pixel bitmap or a font shape."""
        if block:
            bm = _bitmap(txt)
            px = min(px_max, inner_w / len(bm[0]))
            return dict(bm=bm, px=px, h=len(bm) * px)
        return dict(txt=txt, size=size, font=font, h=size)

    # vertical layout, top to bottom
    margin = 7.0
    y = 0.0                              # running offset down from the top edge
    y += margin
    hole_cy = -(y + p.hole_d / 2)
    y += p.hole_d + 4.0
    title_spec = spec(p.title, p.title_size, p.title_px, p.font)
    title_cy = -(y + title_spec['h'] / 2)
    y += title_spec['h'] + 3.0
    qr_top = -y
    y += p.qr_size + quiet * 0.5
    # No small labels: they were too fine to print. SSID line first, password second.
    texts = [p.ssid] if p.security.upper() == 'NOPASS' else [p.ssid, p.password]
    lines = []                           # (spec, centre_y)
    for txt in texts:
        s = spec(txt, p.text_size, p.text_px, p.mono_font)
        y += 2.5 if block else 0.5
        lines.append((s, -(y + s['h'] / 2)))
        y += s['h']
    y += margin
    height = y

    # centre the plate on the origin: shift everything by +height/2
    shift = height / 2
    with BuildPart() as bp:
        with BuildSketch():
            RectangleRounded(p.width, height, p.corner_r)
        extrude(amount=p.base_h)
        with Locations((0, hole_cy + shift, 0)):
            Cylinder(p.hole_d / 2, p.base_h * 3, mode=Mode.SUBTRACT)
    base_shape = bp.part

    # Text is inlaid: pockets cut into the white base, black fills them and
    # stands relief_h above the surface. White walls around every letter keep
    # thin strokes bonded and stop the nozzle dragging black strings over bare white.
    # (Block text is plain raised rectangles like the QR, so no inlay for it.)
    inset = 0.0 if block else min(p.text_inset, p.base_h - 0.4)
    z0, z1 = p.base_h, p.base_h + p.relief_h
    text_parts = []                      # font style: (shape, centre_y)
    if not block:
        t, _ = _text(p.title, p.title_size, p.font, inner_w)
        text_parts.append((t, title_cy + shift))
        for s, cy in lines:
            t, _ = _text(s['txt'], s['size'], s['font'], inner_w, True)   # bold: thin strokes don't survive a 0.4 mm nozzle
            text_parts.append((t, cy + shift))
    if inset > 0:
        for t, cy in text_parts:
            pocket = Pos(0, cy, z0 - inset) * _extrude_text(t, inset + 0.01)
            base_shape = base_shape - pocket

    base = Mesh()
    base.add_shape(base_shape)

    relief = Mesh()
    # QR modules (dark = raised black on white plate)
    x_left = -p.qr_size / 2
    y_top = qr_top + shift
    for r, c0, c1 in qr_runs(matrix):
        relief.add_box(x_left + c0 * mod, y_top - (r + 1) * mod, z0,
                       x_left + c1 * mod, y_top - r * mod, z1)
    # title + text lines
    for t, cy in text_parts:
        relief.add_shape(_extrude_text(t, p.relief_h + inset), 0, cy, z0 - inset)
    if block:
        for s, cy in [(title_spec, title_cy)] + lines:
            px, bm = s['px'], s['bm']
            xl, yt = -len(bm[0]) * px / 2, cy + shift + s['h'] / 2
            for r, c0, c1 in qr_runs(bm):
                relief.add_box(xl + c0 * px, yt - (r + 1) * px, z0, xl + c1 * px, yt - r * px, z1)
    return base, relief, (p.width, height)


def _grow(f, d):
    """Thicken a 2D face outward by d mm (holes shrink by d)."""
    def one(w, amt):
        r = w.offset_2d(amt)
        return r[0] if isinstance(r, list) else r
    return Face(one(f.outer_wire(), d), [one(w, -d) for w in f.inner_wires()])


def _extrude_text(t, h, grow=0.15):
    """Text() is already a 2D-face compound at z=0; thicken it a touch (thin
    strokes drop out of the slice) and give it height."""
    return Compound([extrude(_grow(f, grow) if grow else f, amount=h) for f in t.faces()])


# --------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------


def write_stl(path, mesh: Mesh):
    import struct
    with open(path, 'wb') as f:
        f.write(b'wifi-hanger'.ljust(80, b'\0'))
        f.write(struct.pack('<I', len(mesh.tris)))
        for a, b, c in mesh.tris:
            va, vb, vc = mesh.verts[a], mesh.verts[b], mesh.verts[c]
            ux, uy, uz = (vb[i] - va[i] for i in range(3))
            wx, wy, wz = (vc[i] - va[i] for i in range(3))
            nx, ny, nz = uy * wz - uz * wy, uz * wx - ux * wz, ux * wy - uy * wx
            ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
            f.write(struct.pack('<12fH', nx / ln, ny / ln, nz / ln, *va, *vb, *vc, 0))


def write_3mf(path, base: Mesh, relief: Mesh, extruders=(1, 2), names=('base', 'relief')):
    """One object made of two parts (components), each tied to a filament slot.

    Uses the Orca / Bambu layout: a mesh object per part, a parent object that
    lists them as components, and Metadata/model_settings.config carrying the
    per-part extruder. (The older PrusaSlicer-style volume config is ignored by
    Orca, which then prints everything in one filament.)
    """
    def mesh_xml(m: Mesh):
        vx = ''.join(f'<vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in m.verts)
        tx = ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.tris)
        return f'<mesh><vertices>{vx}</vertices><triangles>{tx}</triangles></mesh>'

    model = ('<?xml version="1.0" encoding="UTF-8"?>'
             '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             '<metadata name="Application">wifi-hanger</metadata>'
             f'<resources><object id="1" type="model">{mesh_xml(base)}</object>'
             f'<object id="2" type="model">{mesh_xml(relief)}</object>'
             '<object id="3" type="model"><components>'
             '<component objectid="1"/><component objectid="2"/></components></object></resources>'
             # centre on the bed origin, sit on z=0 (already true), so slicers drop it mid-bed
             '<build><item objectid="3" transform="1 0 0 0 1 0 0 0 1 128 128 0" printable="1"/></build></model>')
    cfg = ('<?xml version="1.0" encoding="UTF-8"?><config><object id="3">'
           '<metadata key="name" value="wifi-hanger"/>'
           f'<metadata key="extruder" value="{extruders[0]}"/>'
           f'<part id="1" subtype="normal_part"><metadata key="name" value="{names[0]}"/>'
           f'<metadata key="extruder" value="{extruders[0]}"/></part>'
           f'<part id="2" subtype="normal_part"><metadata key="name" value="{names[1]}"/>'
           f'<metadata key="extruder" value="{extruders[1]}"/></part>'
           '</object></config>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    ctypes = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', ctypes)
        z.writestr('_rels/.rels', rels)
        z.writestr('3D/3dmodel.model', model)
        z.writestr('Metadata/model_settings.config', cfg)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description='Printable two-colour Wi-Fi QR hanger')
    ap.add_argument('--ssid', required=True)
    ap.add_argument('--password', help='omit to be prompted, or set WIFI_PASSWORD')
    ap.add_argument('--security', default='WPA', choices=['WPA', 'WEP', 'nopass'])
    ap.add_argument('--hidden', action='store_true', help='network does not broadcast its name')
    ap.add_argument('--title', default='WiFi')
    ap.add_argument('--out', default='wifi_hanger', help='output path prefix')
    ap.add_argument('--width', type=float, default=80.0)
    ap.add_argument('--qr-size', type=float, default=56.0)
    ap.add_argument('--ecc', default='M', choices=list('LMQH'))
    ap.add_argument('--base-extruder', type=int, default=1, help='filament slot for the base (1-based)')
    ap.add_argument('--relief-extruder', type=int, default=2, help='filament slot for the black relief')
    ap.add_argument('--text-style', default='block', choices=['block', 'font'],
                    help='block: chunky pixel letters built from rectangles (default, slices reliably); font: outline font')
    ap.add_argument('--text-inset', type=float, default=0.6, help='font style only: sink text this deep into the base')
    ap.add_argument('--font', default='Arial')
    ap.add_argument('--mono-font', default='Menlo')
    a = ap.parse_args(argv)

    pw = a.password if a.password is not None else os.environ.get('WIFI_PASSWORD')
    if pw is None and a.security != 'nopass':
        pw = getpass.getpass('Wi-Fi password: ')
    p = Params(a.ssid, pw or '', a.security, a.hidden, a.title, a.width, a.qr_size,
               ecc=a.ecc, text_style=a.text_style, text_inset=a.text_inset, font=a.font, mono_font=a.mono_font)
    base, relief, (w, h) = build(p)
    write_3mf(a.out + '.3mf', base, relief, (a.base_extruder, a.relief_extruder))
    write_stl(a.out + '_base.stl', base)
    write_stl(a.out + '_relief.stl', relief)
    print(f'plate {w:.0f} x {h:.0f} mm, {p.base_h + p.relief_h:.1f} mm thick -> {a.out}.3mf (+ _base.stl, _relief.stl)')


if __name__ == '__main__':
    sys.exit(main())
