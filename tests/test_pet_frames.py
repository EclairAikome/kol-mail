"""Her frames ready before they are due (pet/frames.py): what stays decoded, what is decoded next, the decoding
thread, the count of lost frames, and on Windows that the window's thread never decodes and that the resident
pictures are locked in memory."""

import ctypes
import json
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pet import brain, frames, sprites  # noqa: E402

PET_DIR = Path(__file__).resolve().parents[1] / "pet" / "whale-girl"
OUTFIT_DIRS = sorted(p.parent for p in PET_DIR.parent.glob("*/pet.json"))


def made_up(folder: Path) -> sprites.Sprites:
    """idle on a 10-frame clip (bands of 2) with props; a 3-band one-off of its own; drag on another clip."""
    names = [f"c.{i}.png" for i in range(5)] + ["o.0.png", "o.1.png", "h.0.png", "h.1.png", "h.2.png",
                                                 "d.0.png", "d.1.png", "d.2.png"]
    for n in names:
        (folder / n).write_bytes(b"")
    km = {"version": 2, "cell": [100, 200],
          "clips": {"sway": {"bands": [[f"c.{i}.png"] for i in range(5)], "per": 2, "frames": 10},
                    "walk": {"bands": [["d.0.png"], ["d.1.png"], ["d.2.png"]], "per": 2, "frames": 6}},
          "states": {"idle": {"clip": "sway", "frames": 10, "fps": 60,
                              "overlay": {"bands": [["o.0.png"], ["o.1.png"]], "per": 5, "frames": 10,
                                          "box": [10, 20, 30, 40]}},
                     "hop": {"bands": [["h.0.png"], ["h.1.png"], ["h.2.png"]], "per": 2, "frames": 6, "fps": 60},
                     "drag-left": {"clip": "walk", "frames": 6, "fps": 60}}}
    (folder / "pet.json").write_text(json.dumps({"kolmail": km}), encoding="utf-8")
    return sprites.load(folder)


def k(folder: Path, name: str, cols=None):
    return ((folder / name).resolve(), cols)


# ---------------------------------------------------------------- what stays decoded, what comes next

def test_every_move_s_start_and_all_of_idle_s_turn_stay_decoded_starts_first(tmp_path):
    s = made_up(tmp_path)
    res = frames.resident(s)
    heads = [k(tmp_path, "c.0.png"), k(tmp_path, "c.1.png"), k(tmp_path, "o.0.png", (10, 30)),
             k(tmp_path, "o.1.png", (10, 30)), k(tmp_path, "h.0.png"), k(tmp_path, "h.1.png"),
             k(tmp_path, "d.0.png"), k(tmp_path, "d.1.png")]
    assert res[:len(heads)] == heads  # the start of every state first: whatever comes soon after she is up
    assert res[len(heads):] == [k(tmp_path, f"c.{i}.png") for i in (2, 3, 4)]  # then the rest of idle's turn
    assert k(tmp_path, "h.2.png") not in res and k(tmp_path, "d.2.png") not in res


def test_what_comes_next_goes_round_a_loop_and_stops_at_a_one_off_s_end(tmp_path):
    s = made_up(tmp_path)
    idle, hop = s.get("idle"), s.get("hop")
    ahead = frames.upcoming(s, idle, 8, loop=True)
    assert ahead[:4] == [k(tmp_path, "c.4.png"), k(tmp_path, "o.1.png", (10, 30)), k(tmp_path, "c.0.png"),
                         k(tmp_path, "o.0.png", (10, 30))]  # step 8, then round to the start
    assert frames.upcoming(s, hop, 4, loop=False) == [k(tmp_path, "h.2.png")]
    assert frames.keys_of(hop, s.cell, 3) == (k(tmp_path, "h.1.png"), None)


def test_room_holds_a_whole_loop_but_only_what_is_ahead_of_a_one_off(tmp_path):
    s = made_up(tmp_path)
    res = frames.resident(s)
    assert frames.room(s, res, one_off={"hop"}) == 1 + 2  # drag's last picture, and two to spare
    for folder in OUTFIT_DIRS:
        s = sprites.load(folder)
        res = set(frames.resident(s))
        room = frames.room(s, res, brain.ONE_OFF)
        for name, st in s.states.items():
            base, over = frames.plays(s, st)
            if name not in brain.ONE_OFF:  # a loop never decodes the same picture again each round
                assert len([x for x in base + over if x not in res]) <= room, (folder.name, name)
            head = 1 if any(st.room) else 2  # a move with room: its first, two to four times as big a picture
            for x in frames.upcoming(s, st, 0, name not in brain.ONE_OFF)[:head]:
                assert x in res, (folder.name, name)  # every move's first moments are there at once
            if any(st.room):  # and no more of it than that
                assert [x for x in base if x in res] == base[:1], (folder.name, name)


def png_size(path: Path) -> tuple[int, int]:
    return struct.unpack(">II", path.read_bytes()[16:24])


@pytest.mark.parametrize("folder", OUTFIT_DIRS, ids=lambda p: p.name)
def test_what_stays_decoded_fits_in_memory_on_windows_and_on_a_mac(folder):
    """At 中 on Windows (half the pictures' pixels a side, 4 bytes each) and on a Mac (all of them, 4 bytes and an
    alpha byte a point): resident plus room, the most it takes."""
    s = sprites.load(folder)
    res = frames.resident(s)
    room = frames.room(s, res, brain.ONE_OFF)

    def pixels(key):
        w, h = png_size(key[0])
        return ((key[1][1] - key[1][0] + 8) if key[1] else w) * h

    d = s.density
    windows = sum(pixels(x) for x in res) * 4 / d / d + room * s.cell[0] * s.cell[1] * 5 * 4 / d / d
    mac = sum(pixels(x) for x in res) * (4 + 1 / d / d) + room * s.cell[0] * s.cell[1] * 5 * 4.25
    assert windows < 100 << 20 and mac < 400 << 20, (windows / 2 ** 20, mac / 2 ** 20)


# ---------------------------------------------------------------- the decoding thread

class Made:
    def __init__(self, key):
        self.key, self.nbytes, self.closed = key, 10, False
        self.thread = threading.current_thread()

    def close(self):
        self.closed = True


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


def test_the_window_never_waits_and_the_decoder_makes_what_is_asked_first():
    order = []
    gate = threading.Event()

    def make(key):
        gate.wait(5)
        order.append(key)
        return Made(key)

    loader = frames.Loader(make, ["p1", "p2"], extra=2)
    try:
        assert loader.get("a") is None  # at once, never a wait
        loader.want(["a", "b"])
        gate.set()
        wait_for(lambda: loader.ready(["a", "b", "p1", "p2"]))
        assert order.index("a") < order.index("b") < order.index("p2")  # what she shows next before the rest
        assert all(loader.get(x).thread is not threading.current_thread() for x in ("a", "b", "p1", "p2"))
    finally:
        loader.close()


def test_room_is_made_by_the_window_s_thread_and_never_from_resident_or_wanted_ones():
    loader = frames.Loader(Made, ["p"], extra=2)
    try:
        loader.want(["a", "b", "c"])
        wait_for(lambda: loader.ready(["p", "a", "b", "c"]))
        a = loader.items["a"]  # (get would make it the newest)
        assert not a.closed  # three others, room for two: only the window's thread lets one go
        gone = loader.want(["c", "d"])
        assert a in gone and a.closed and loader.get("p") is not None
        wait_for(lambda: loader.ready(["d"]))
        gone = loader.want(["d", "e"])
        assert loader.get("d") is not None and loader.get("p") is not None
        assert all(g.key not in ("d", "e", "p") for g in gone)
    finally:
        loader.close()
    assert loader.items == {}


def test_a_new_size_drops_everything_and_what_was_under_way_is_never_handed_out():
    started, gate = threading.Event(), threading.Event()
    old = []

    def slow(key):
        started.set()
        gate.wait(5)
        m = Made(key)
        old.append(m)
        return m

    loader = frames.Loader(slow, ["p"], extra=4)
    try:
        started.wait(5)  # "p" at the old size is being made
        loader.reset(lambda key: Made(("new", key)))
        gate.set()
        wait_for(lambda: loader.ready(["p"]))
        assert loader.get("p").key == ("new", "p")
        wait_for(lambda: old and old[0].closed)  # made at the old size: closed where it was made
    finally:
        loader.close()


def test_a_picture_that_fails_is_tried_again_later_and_the_others_still_come():
    t = [0.0]
    calls = []

    def make(key):
        calls.append(key)
        if key == "bad":
            raise OSError("locked")
        return Made(key)

    loader = frames.Loader(make, [], extra=4, clock=lambda: t[0])
    try:
        loader.want(["bad", "good"])
        wait_for(lambda: loader.ready(["good"]))
        loader.want(["bad", "good"])
        time.sleep(0.05)
        assert calls.count("bad") == 1
        t[0] += frames.RETRY_AFTER + 1
        loader.want(["bad"])
        with loader.cond:
            loader.cond.notify_all()
        wait_for(lambda: calls.count("bad") == 2)
    finally:
        loader.close()


def test_the_decoder_hurries_only_for_what_the_window_waits_for():
    seen = []
    loader = frames.Loader(Made, ["p1", "p2"], extra=4, on_urgency=seen.append, start=False)
    loader.want(["a"])
    loader.start()
    try:
        wait_for(lambda: loader.ready(["a", "p1", "p2"]))
        assert seen == [True, False]  # "a" first, in a hurry; then the resident ones, at an ordinary pace
    finally:
        loader.close()


def test_her_first_frame_is_made_right_there_and_a_resident_one_is_kept_in_memory():
    kept = []
    loader = frames.Loader(Made, ["p"], extra=2, on_resident=kept.append, start=False)
    first = loader.now("p")
    assert first.thread is threading.current_thread() and kept == [first] and loader.now("p") is first
    loader.close()
    assert first.closed


# ---------------------------------------------------------------- frames that never reached the screen

def test_lost_frames_are_counted_within_a_state_and_at_its_late_start():
    t = [0.0]
    stats = frames.FrameStats(clock=lambda: t[0], every=60.0)
    for step in (0, 1, 2, 5, 6):  # 3 and 4 never shown
        t[0] += 0.017
        stats.frame("idle", step, 10, True, 16.7)
    stats.frame("idle", 1, 10, True, 16.7)  # round again: 7, 8, 9, 0 lost
    stats.frame("hop", 3, 6, False, 16.7)  # a new move whose first frame came up three steps late
    stats.pause()
    stats.frame("idle", 9, 10, True, 16.7)  # after being hidden: nothing lost
    assert stats.lost == 2 + 4 + 3 and stats.shown == 8
    stats.not_ready()
    t[0] += 61
    line = stats.maybe_say()
    assert line.startswith("pet frames: 8 shown, 9 lost, 1 waits") and stats.lost == 0
    assert stats.maybe_say(force=True) is None  # nothing lost since: nothing said


# ---------------------------------------------------------------- Windows: the window's thread never decodes

@pytest.fixture
def gdiplus():
    from pet import win
    token = ctypes.c_size_t()
    win.check(win.GdiplusStartup(ctypes.byref(token), ctypes.byref(win.GdiplusStartupInput(1, None, False, False)),
                                 None), "Startup")
    return win


def window(win, monkeypatch, clock):
    s = sprites.load(PET_DIR)
    w = win.PetWindow.__new__(win.PetWindow)
    w.sprites, w.size, w.mix, w.scale, w.own_dpi = s, s.size, None, 1.0, lambda: 1.0
    w.brain = brain.Brain(lambda st: s.get(st).loop_ms, "b", now=lambda: clock[0])
    w.shown_state, w.frame, w.started, w.shown_key, w.hidden_for_fullscreen = "", -1, 0.0, None, False
    w.stats, w.pos, w.hwnd = frames.FrameStats(), (0, 0), None
    w.resident = frames.resident(s)
    w.strips = frames.Loader(w.make_strips(w.size), w.resident, frames.room(s, w.resident, brain.ONE_OFF),
                             start=False)
    shown = []
    monkeypatch.setattr(win, "UpdateLayeredWindow", lambda *a: shown.append((w.shown_state, w.frame)) or 1)
    monkeypatch.setattr(win, "GetDC", lambda h: None)
    monkeypatch.setattr(win, "ReleaseDC", lambda h, dc: 1)
    return w, shown


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows drawing code")
def test_on_windows_every_picture_but_the_first_is_decoded_off_the_window_s_thread(gdiplus, monkeypatch):
    win = gdiplus
    tick, clock = [0.0], [1000.0]
    monkeypatch.setattr(win.time, "perf_counter", lambda: tick[0])
    w, shown = window(win, monkeypatch, clock)
    makers = []
    real = win.Strip.__init__

    def strip_init(self, *a, **kw):
        makers.append(threading.current_thread())
        real(self, *a, **kw)

    monkeypatch.setattr(win.Strip, "__init__", strip_init)
    try:
        w.make_now()  # her first frame and the picture after it: on this thread, before she shows
        first = len(makers)
        w.strips.start()
        w.brain.on_touch("tail")  # a move whose pictures are not all resident
        end = time.monotonic() + 20
        while len(makers) <= first + 10 and time.monotonic() < end:  # a busy test machine decodes slowly
            tick[0] += 1 / 120
            w.render()
            time.sleep(0.004)
        assert 1 <= first <= 4 and all(t is threading.current_thread() for t in makers[:first])
        assert len(makers) > first + 10
        assert all(t is not threading.current_thread() for t in makers[first:])  # never again on the window's
        spout = [f for name, f in shown if name == "spout"]
        assert spout[0] == 0 and spout == sorted(spout)  # from its first frame on, never backwards
    finally:
        w.strips.close()
        if w.mix:
            w.mix.close()


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows drawing code")
def test_on_windows_a_move_waits_for_its_first_frame_rather_than_start_halfway(gdiplus, monkeypatch):
    win = gdiplus
    tick, clock = [0.0], [1000.0]
    monkeypatch.setattr(win.time, "perf_counter", lambda: tick[0])
    w, shown = window(win, monkeypatch, clock)
    try:
        w.brain.on_touch("tail")
        for _ in range(30):  # half a second and nothing decoded (no decoding thread here)
            tick[0] += 1 / 60
            w.render()
        assert shown == [] and w.frame == -1 and w.stats.waited == 30
        w.make_now()
        tick[0] += 1 / 60
        w.render()
        assert shown == [("spout", 0)]
    finally:
        w.strips.close()


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows drawing code")
def test_on_windows_props_scaled_alone_match_the_whole_frame_scaled(gdiplus):
    win = gdiplus
    s = sprites.load(PET_DIR)
    st = s.get("sending")
    box = st.overlay.box
    for size in ((165, 268), (220, 358), (275, 448)):
        full = win.Strip(st.overlay.bands[0], s.cell, size)
        part = win.Strip(st.overlay.bands[0], s.cell, size, (box[0], box[2]))
        try:
            assert (part.x0, part.x0 + part.w) == win.shown_columns(box[0], box[2], s.cell[0], size[0])
            P = ctypes.POINTER(ctypes.c_uint8)
            fb, pb = ctypes.cast(full.bits, P), ctypes.cast(part.bits, P)
            worst = max(abs(fb[(y * full.w + part.x0 + x) * 4 + c] - pb[(y * part.w + x) * 4 + c])
                        for y in range(0, part.h, 3) for x in range(part.w) for c in range(4))
            assert worst <= 3, size  # the same pixels, give or take rounding
        finally:
            full.close()
            part.close()


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows system calls")
def test_on_windows_resident_pictures_stay_in_memory_when_windows_trims_the_pet(gdiplus):
    from pet import winboost
    win = gdiplus
    psapi = ctypes.WinDLL("psapi")

    class Info(ctypes.Structure):
        _fields_ = [("VirtualAddress", ctypes.c_void_p), ("Flags", ctypes.c_size_t)]

    def in_memory(strip) -> float:
        pages = [Info(strip.bits.value + off, 0) for off in range(0, strip.nbytes, 4096)]
        arr = (Info * len(pages))(*pages)
        psapi.QueryWorkingSetEx(ctypes.c_void_p(-1), arr, ctypes.sizeof(arr))
        return sum(a.Flags & 1 for a in arr) / len(pages)

    s = sprites.load(PET_DIR)
    locker = winboost.Locker()
    kept = win.Strip(s.get("idle").layer.bands[0], s.cell, s.size)
    plain = win.Strip(s.get("idle").layer.bands[1], s.cell, s.size)
    try:
        assert locker.keep(kept.bits.value, kept.nbytes)
        kept.locker = locker
        psapi.EmptyWorkingSet(ctypes.c_void_p(-1))  # what Windows does to a process when memory runs short
        assert in_memory(kept) == 1.0 and in_memory(plain) < 0.5
    finally:
        kept.close()
        plain.close()
    assert locker.locked == 0  # let go as it was closed
