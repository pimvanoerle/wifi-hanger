"""Tests for verify.py: a synthetic slice (scan lines over the model's ink) stands in for a real slicer.

    pip install pytest && pytest test_verify.py
"""
import numpy as np
import pytest

import verify
import wifi_hanger as wh

SSID, PW = 'CabinNet', 'k7Gh3Qz9pL'
PAYLOAD = f'WIFI:T:WPA;S:{SSID};P:{PW};;'


@pytest.fixture(scope='module')
def stl(tmp_path_factory):
    d = tmp_path_factory.mktemp('hanger')
    _, relief, _ = wh.build(wh.Params(SSID, PW))
    path = d / 'relief.stl'
    wh.write_stl(str(path), relief)
    return str(path)


def fake_gcode(stl, path, drop=None, bed=(100.0, 90.0)):
    """Write a G-code file that lays down the model's ink as scan lines in tool T1.
    drop = (label, char_index) blanks one letter, like a slicer losing its thin strokes."""
    model, (z0, z1) = verify.model_canvas(verify.read_tris(stl))
    ink = model.ink.copy()
    if drop:
        bands = verify.line_bands(ink)
        qr = verify.qr_band(bands)
        lines = verify.glyph_cells(ink, bands, qr, [('title', 'WiFi'), ('ssid', SSID), ('password', PW)])
        for label, _, cells in lines:
            if label == drop[0]:
                _, c0, c1, r0, r1 = cells[drop[1]]
                ink[r0:r1 + 1, c0:c1 + 1] = False
    out = ['M83', 'T0', 'G1 Z0.2', 'G1 X5 Y5 E1', 'T1']
    z = z0
    while z < z1 - 1e-6:
        z = round(z + 0.2, 3)
        out.append(f'G1 Z{z}')
        for row in range(0, ink.shape[0], 4):          # ~0.33 mm spacing: lines overlap like a solid layer
            runs = np.diff(np.concatenate(([0], ink[row].astype(np.int8), [0])))
            for s, e in zip(np.where(runs == 1)[0], np.where(runs == -1)[0]):
                x_a, y = model.mm(s, row)
                x_b, _ = model.mm(e, row)
                out += [f'G0 X{x_a + bed[0]:.3f} Y{y + bed[1]:.3f}', f'G1 X{x_b + bed[0]:.3f} Y{y + bed[1]:.3f} E0.05']
    path.write_text('\n'.join(out))
    return str(path)


def run(stl, gcode, tmp_path, capsys):
    code = verify.main([stl, PAYLOAD, str(tmp_path / 'p.png'), '--gcode', gcode])
    return code, capsys.readouterr().out


def test_model_only(stl, tmp_path, capsys):
    assert verify.main([stl, PAYLOAD, str(tmp_path / 'p.png')]) == 0
    assert 'MATCH' in capsys.readouterr().out


def test_good_slice_passes(stl, tmp_path, capsys):
    code, out = run(stl, fake_gcode(stl, tmp_path / 'ok.gcode'), tmp_path, capsys)
    assert code == 0, out
    assert 'slice QR: MATCH' in out and 'slice text: OK' in out


@pytest.mark.parametrize('line,idx,ch', [('password', 3, 'h'), ('password', 4, '3'), ('ssid', 0, 'C'), ('password', 9, 'L')])
def test_dropped_letter_is_named(stl, tmp_path, capsys, line, idx, ch):
    code, out = run(stl, fake_gcode(stl, tmp_path / 'bad.gcode', drop=(line, idx)), tmp_path, capsys)
    assert code == 1
    assert f'{line} character {idx + 1} {ch!r}' in out


def test_wrong_tool_number_is_explained(stl, tmp_path, capsys):
    code = verify.main([stl, PAYLOAD, str(tmp_path / 'p.png'), '--gcode', fake_gcode(stl, tmp_path / 'g.gcode'),
                        '--relief-tool', '3'])
    assert code == 1
    assert 'wrong tool number' in capsys.readouterr().out
