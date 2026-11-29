"""Her move's room: frames bigger than the cell, and the window grown round her while they show (pet.json "room")."""

import ctypes
import json
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pet import frames, sprites  # noqa: E402

CELL = (100, 200)
ROOM = [40, 20, 60, 8]  # left, top, right, bottom: whole points (density 2) and part map pixels (scale 2)


def png(path: Path, w: int, h: int, rgba):
    """An RGBA PNG of one colour, `rgba(x, y)` per pixel, without any image library."""
    rows = b"".join(b"\0" + b"".join(bytes(rgba(x, y)) for x in range(w)) for y in range(h))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def roomy_pet(folder: Path, room=ROOM, **show) -> Path:
    """An idle clip of 2 frames and a move ("show") of 3 frames of its own with room round the cell. The move's
    frames are see-through but for a solid square at the cell's top left corner (her) and one in the room to the
    left of it (her sword)."""
    cw, ch = CELL
    left, top, right, bottom = room
    fw, fh = cw + left + right, ch + top + bottom

    def move(x, y):
        y %= fh
        her = left <= x < left + 10 and top <= y < top + 10
        sword = 0 <= x < 10 and top <= y < top + 10
        return (200, 30, 30, 255) if her or sword else (0, 0, 0, 0)
    png(folder / "c.0.png", cw, 2 * ch, lambda x, y: (10, 20, 200, 255))
    png(folder / "s.0.png", fw, 3 * fh, move)
    for name, (w, h) in (("c.0.parts.png", (cw // 2, ch)), ("s.0.parts.png", (fw // 2, 3 * fh // 2))):
        png(folder / name, w, h, lambda x, y: (40, 0, 0, 255))
    meta = {"kolmail": {"version": 2, "cell": list(CELL), "density": 2,
                        "clips": {"sway": {"bands": [["c.0.png", "c.0.parts.png"]], "per": 5, "frames": 2}},
                        "states": {"idle": {"clip": "sway", "frames": 2, "fps": 30},
                                   "show": {"bands": [["s.0.png", "s.0.parts.png"]], "per": 5, "frames": 3,
                                            "fps": 30, "room": room, **show}},
                        "parts": {"scale": 2, "names": ["", "body"]}}}
    (folder / "pet.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def test_a_move_with_room_has_bigger_frames_and_clicks_reach_into_its_room(tmp_path):
    s = sprites.load(roomy_pet(tmp_path))
    show, idle = s.get("show"), s.get("idle")
    assert show.room == (40, 20, 60, 8) and idle.room == sprites.NO_ROOM
    assert s.cell_of(show) == (200, 228) and s.cell_of(idle) == CELL and s.size == (50, 100)  # her window: the cell
    assert show.layer.at(1, s.cell_of(show)) == (tmp_path.resolve() / "s.0.png", 0, 228)
    assert s.room_shown(show, (50, 100)) == (20, 10, 30, 4)  # at 中: half the pixels
    assert s.room_shown(show, (63, 125)) == (25, 12, 38, 5)  # at 大, rounded
    assert s.room_shown(idle, (50, 100)) == sprites.NO_ROOM
    # (x, y) of the cell: her sword left of it reads the room's columns of the move's part map
    (parts, px, py), = s.part_lookups("show", 1, -35, 5)
    assert parts.name == "s.0.parts.png" and (px, py) == (2, 114 + 12)
    assert s.part_lookups("show", 0, -41, 5) == []  # past the room
    assert s.part_lookups("show", 0, 159, 207)[0][1:] == (99, 113)  # the room's last pixel at the right and bottom
    assert s.part_lookups("idle", 0, -1, 5) == []  # no room: only the cell


@pytest.mark.parametrize("room, state", [
    ([40, 20, 60], {}), ([40, 20, 60, "8"], {}), ([41, 20, 60, 8], {}), ([40, 20, 60, 7], {}),
    ([-4, 20, 60, 8], {}), ([4096, 0, 0, 0], {}), ("wide", {}), (None, {}),
    (ROOM, {"overlay": {"bands": [["c.0.png"]], "per": 5, "frames": 1, "pick": [0, 0, 0]}}),
])
def test_room_that_does_not_add_up_is_refused(tmp_path, room, state):
    folder = roomy_pet(tmp_path, **state)
    meta = json.loads((folder / "pet.json").read_text(encoding="utf-8"))
    meta["kolmail"]["states"]["show"]["room"] = room
    (folder / "pet.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError):
        sprites.load(folder)


def test_room_only_on_frames_of_its_own(tmp_path):
    folder = roomy_pet(tmp_path)
    meta = json.loads((folder / "pet.json").read_text(encoding="utf-8"))
    meta["kolmail"]["states"]["idle"]["room"] = [4, 4, 4, 4]
    (folder / "pet.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError):
        sprites.load(folder)


def test_the_shipped_moves_with_room_fit_their_pictures():
    """Every outfit's frames are as big as its cell and room say, so no frame is cut from the wrong place."""
    pet_root = Path(__file__).resolve().parents[1] / "pet"
    for folder in sorted(p.parent for p in pet_root.glob("*/pet.json")):
        s = sprites.load(folder)
        for name, st in s.states.items():
            fw, fh = s.cell_of(st)
            for band in st.layer.bands:
                w, h = struct.unpack(">II", band.read_bytes()[16:24])
                assert w == fw and h % fh == 0, (folder.name, name, band.name)


# ---------------------------------------------------------------- Windows: the window grows round her

@pytest.fixture
def gdiplus():
    if sys.platform != "win32":
        pytest.skip("the Windows window code")
    from pet import win
    token = ctypes.c_size_t()
    win.check(win.GdiplusStartup(ctypes.byref(token), ctypes.byref(win.GdiplusStartupInput(1, None, False, False)),
                                 None), "Startup")
    return win


def roomy_window(win, folder: Path, size=(50, 100)):
    w = win.PetWindow.__new__(win.PetWindow)
    w.sprites, w.size, w.mix, w.scale, w.own_dpi = sprites.load(folder), size, None, 1.0, lambda: 1.0
    w.strips = frames.Loader(w.make_strips(size), [], 64, start=False)
    w.stats = frames.FrameStats()
    w.pos, w.room, w.hwnd = (300, 400), sprites.NO_ROOM, None
    return w


def test_on_windows_the_move_s_frames_are_made_at_the_window_s_size_with_their_room(gdiplus, tmp_path):
    win = gdiplus
    w = roomy_window(win, roomy_pet(tmp_path))
    show = w.sprites.get("show")
    try:
        w.strips.now(frames.keys_of(show, w.sprites.cell, 2)[0])
        _, x, y = w.picture(show, 2)
        strip = w.strips.get(frames.keys_of(show, w.sprites.cell, 2)[0])
        assert (strip.w, strip.h) == (100, 3 * 114) and (x, y) == (0, 2 * 114)  # 50+20+30 by 100+10+4, at half
        alpha = lambda px, py: ctypes.cast(strip.bits, ctypes.POINTER(ctypes.c_uint32))[py * strip.w + px] >> 24
        assert alpha(22, 2 * 114 + 12) > 200  # her square at the cell's corner: 20 + 2, 10 + 2
        assert alpha(2, 2 * 114 + 12) > 200  # her sword in the room
        assert alpha(60, 2 * 114 + 60) == 0  # the air
    finally:
        w.strips.close()


def test_on_windows_the_window_grows_round_her_while_the_move_shows_and_she_stays_put(gdiplus, tmp_path, monkeypatch):
    win = gdiplus
    w = roomy_window(win, roomy_pet(tmp_path))
    shown, moved, real = [], [], [win.W.RECT(300, 400, 350, 500)]
    monkeypatch.setattr(win, "UpdateLayeredWindow", lambda hwnd, dc, pt, size, src, at, *rest: (
        shown.append((pt._obj.x, pt._obj.y, size._obj.cx, size._obj.cy)),
        real.__setitem__(0, win.W.RECT(pt._obj.x, pt._obj.y, pt._obj.x + size._obj.cx, pt._obj.y + size._obj.cy)),
        1)[-1])
    monkeypatch.setattr(win, "SetWindowPos", lambda hwnd, after, x, y, *rest: moved.append((x, y)))

    def window_rect(hwnd, r):
        for side in ("left", "top", "right", "bottom"):
            setattr(r._obj, side, getattr(real[0], side))
    monkeypatch.setattr(win, "GetWindowRect", window_rect)
    monkeypatch.setattr(win, "GetDC", lambda h: None)
    monkeypatch.setattr(win, "ReleaseDC", lambda h, dc: None)
    w.place_bubble = lambda: None
    state = ["show"]
    w.current = lambda: (state[0], w.sprites.states[state[0]], 1, False)
    w.shown_key, w.frame, w.started, w.hidden_for_fullscreen, w.tick_hz = ("show", None), -1, 0.0, False, 60.0
    try:
        for st in w.sprites.states.values():
            for i in range(st.frames):
                w.strips.now(frames.keys_of(st, w.sprites.cell, i)[0])
        w.render(force=True)
        assert shown[-1] == (280, 390, 100, 114) and w.room == (20, 10, 30, 4)  # her corner less the room
        r = w.window_rect()
        assert (r.left, r.top, r.right, r.bottom) == (300, 400, 350, 500)  # still hers: the bubble, her place
        w.move(310, 420)  # a drag during the move
        assert moved[-1] == (290, 410) and w.pos == (310, 420)
        state[0] = "idle"
        w.render(force=True)
        assert shown[-1] == (310, 420, 50, 100) and w.room == sprites.NO_ROOM  # her own size again, where she is
    finally:
        w.strips.close()
        if w.mix:
            w.mix.close()


def test_her_own_rectangle_inside_a_grown_window_holds_at_any_scaling(gdiplus):
    win = gdiplus
    r = win.W.RECT(280, 390, 380, 504)  # 100 x 114 at 96 dpi: her 50 x 100 and the room (20, 10, 30, 4)
    mine = win.without_room(r, (20, 10, 30, 4), (50, 100))
    assert (mine.left, mine.top, mine.right, mine.bottom) == (300, 400, 350, 500)
    big = win.W.RECT(420, 585, 570, 756)  # the same window at 150 %: 150 x 171
    mine = win.without_room(big, (20, 10, 30, 4), (50, 100))
    assert (mine.left, mine.top, mine.right, mine.bottom) == (450, 600, 525, 750)
    same = win.without_room(r, sprites.NO_ROOM, (50, 100))
    assert (same.left, same.right) == (280, 380)


def test_a_move_s_pictures_with_room_are_its_own(tmp_path):
    """They are cut by its bigger cell: another state playing them would be cut wrong."""
    folder = roomy_pet(tmp_path)
    meta = json.loads((folder / "pet.json").read_text(encoding="utf-8"))
    meta["kolmail"]["states"]["pat"] = {"bands": [["s.0.png", "s.0.parts.png"]], "per": 5, "frames": 3, "fps": 30}
    (folder / "pet.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError):
        sprites.load(folder)
