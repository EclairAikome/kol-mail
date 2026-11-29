"""Her frames ready before they are due, on Windows and on the Mac alike: the window's thread never decodes a picture.

A picture (five frames) takes some 30 ms to decode, longer than a frame lasts at 60 a second (16.7 ms), and she has
nearly 200 of them, far more than memory should hold at once. So:
- Threads of their own (Loader) decode them. Which frames come next is known in advance (a state plays its steps in
  order, pet.json's "pick" says which frame each one is), so the window's thread says what it shows now and what
  comes within AHEAD_MS (want), and the decoder works down that list.
- Some pictures stay decoded for good (resident): every picture of the states built on idle's clip (the turn she
  plays nearly all the time, and the props of waiting, thinking, a new mail...), and the first PIN_HEAD pictures of
  every other state. Whatever she is made to do (a drag, a touch, a mail), its first moments are ready at once,
  and the decoder has that long to catch up with the rest. A one-off move (her show, 34 pictures) passes through
  a few places of its own (room) and never pushes the resident ones out.
- The props of a state are kept only across the columns they can be in (their "box"): a letter in her hand is a
  few dozen pixels wide, its picture the whole cell.
A picture is named by a Key: its file and, for props, the columns (x0, x1) of the cell kept; the platform's own
loader makes it (win.Strip, macdraw.Strip). Only the window's thread ever closes one, as only it shows them.

FrameStats counts the frames that never reached the screen, and says so in data/pet.log now and then."""

from __future__ import annotations

import collections
import math
import threading
import time
from pathlib import Path
from typing import Callable

PIN_HEAD = 2          # pictures at the start of each state (and of its props) kept decoded for good; one only for a
                      # move with room round the cell (sprites.py), whose pictures are two to four times as big
AHEAD_MS = 700.0      # how far ahead of the frame on screen the decoder works (some eight pictures at 60 a second)
RETRY_AFTER = 30.0    # seconds before a picture that could not be read is tried again
LOG_EVERY = 600.0     # seconds between two lines about lost frames in data/pet.log (only when some were lost)
WORKERS = 1           # decoding threads. Two decode no faster on a busy computer (hyper-threads share a core)
                      # and starve the window's thread: they pass the interpreter to each other, not to it

Key = tuple  # (Path, (x0, x1) | None)


def keys_of(st, cell: tuple[int, int], step: int) -> tuple[Key, Key | None]:
    """The pictures a state's step shows: the clip's (or its own) frame, and the props' frame (None without)."""
    base = (st.layer.at(st.base_frame(step), cell)[0], None)
    if not st.overlay:
        return base, None
    box = st.overlay.box
    return base, (st.overlay.at(st.over_frame(step), cell)[0], (box[0], box[2]) if box else None)


def plays(sprites, st) -> tuple[list[Key], list[Key]]:
    """A state's pictures in the order its steps first use them: the clip's, and the props'."""
    base, over = [], []
    for i in range(st.frames):
        b, o = keys_of(st, sprites.cell, i)
        if b not in base:
            base.append(b)
        if o is not None and o not in over:
            over.append(o)
    return base, over


def resident(sprites) -> list[Key]:
    """The pictures kept decoded for good (see the top), in the order they are first made: the start of every state
    first (idle's first of all), then the rest of the states built on idle's clip. So whatever she is made to do soon
    after she comes up, its start is there already."""
    main = sprites.get("idle").layer
    order = ["idle", *(n for n in sprites.states if n != "idle")]
    out: list[Key] = []
    for name in order:
        st = sprites.states[name]
        base, over = plays(sprites, st)
        head = 1 if any(st.room) else PIN_HEAD
        out += [k for k in base[:head] + over[:head] if k not in out]
    for name in order:
        st = sprites.states[name]
        if st.layer is main:
            base, over = plays(sprites, st)
            out += [k for k in base + over if k not in out]
    return out


def ahead_steps(st) -> int:
    return max(1, math.ceil(AHEAD_MS / min(st.durations)))


def upcoming(sprites, st, step: int, loop: bool) -> list[Key]:
    """The pictures this step and the ones within AHEAD_MS show, in the order they are needed (a loop goes round to
    its start; a one-off stops at its last step)."""
    out: list[Key] = []
    n = st.frames
    for i in range(ahead_steps(st) + 1):
        s = step + i
        if s >= n:
            if not loop:
                break
            s %= n
        for k in keys_of(st, sprites.cell, s):
            if k is not None and k not in out:
                out.append(k)
    return out


def first_pictures(sprites, st, step: int, loop: bool) -> list[Key]:
    """The pictures of this step and the next picture of the clip and of the props: what the window's thread makes
    itself when it cannot wait (her first frame)."""
    base, over = [], []
    for key in upcoming(sprites, st, step, loop):
        (over if key[1] is not None or (st.overlay and key[0] in st.overlay.bands) else base).append(key)
    return base[:2] + over[:2]


def room(sprites, pinned, one_off=()) -> int:
    """How many pictures besides the resident ones may stay decoded: every one of the state that loops through the
    most of them (so none is decoded again each round), or what the decoder works ahead on in any state, whichever
    is more, and two to spare (the next state's first ones come in while the last ones still show). States in
    `one_off` play once (brain.ONE_OFF): only what is ahead of them needs room."""
    pinned = set(pinned)
    most = 0
    for name, st in sprites.states.items():
        if name not in one_off:
            base, over = plays(sprites, st)
            most = max(most, len([k for k in base + over if k not in pinned]))
        for step in range(0, st.frames, max(1, ahead_steps(st) // 4)):
            most = max(most, len([k for k in upcoming(sprites, st, step, name not in one_off) if k not in pinned]))
    return most + 2


class Loader:
    """Decoded pictures, made on threads of their own (WORKERS of them: a busy computer halves their speed). The
    window's thread asks for what it shows (get: the picture, or None while it is not made yet; never a wait), says
    what comes next (want), and is the only one that closes a picture it may have been given. A picture that cannot be
    read is said once and tried again RETRY_AFTER later.

    make(key) decodes one (any thread); on_thread() runs first on each decoding thread; on_urgency(urgent) runs
    there before a picture the window has asked for (True: its priority up) or one it only keeps ready (False: no
    higher than other programs', so filling the resident ones after a start takes nothing from them);
    on_resident(item) runs there for each resident picture once made (to keep it in memory)."""

    def __init__(self, make: Callable, pinned, extra: int, on_thread: Callable = lambda: None,
                 on_resident: Callable = lambda item: None, clock: Callable[[], float] = time.monotonic,
                 start: bool = True, workers: int = WORKERS, on_urgency: Callable = lambda urgent: None):
        self.make, self.pinned, self.extra = make, list(pinned), extra
        self.pinned_set = set(self.pinned)
        self.on_thread, self.on_resident, self.clock = on_thread, on_resident, clock
        self.on_urgency = on_urgency
        self.urgent: set = set()                            # what the window asked for last (want)
        self.items: dict = {}                               # key -> picture
        self.others: collections.OrderedDict = collections.OrderedDict()  # the not resident ones, oldest first
        self.queue: list = []                               # what to make next, most urgent first
        self.busy: set = set()                              # being made right now
        self.failed: dict = {}                              # key -> when to try it again
        self.said: set = set()
        self.generation = 0                                 # a reset (a new size) makes what is under way stale
        self.cond = threading.Condition()
        self.stopped = False
        self.threads = [threading.Thread(target=self._run, daemon=True, name=f"pet-decode-{i}")
                        for i in range(max(1, workers))]
        self._order([])
        if start:
            self.start()

    # ------------------------------------------------------------ the window's thread

    def start(self):
        for t in self.threads:
            if not t.is_alive() and not self.stopped and t.ident is None:
                t.start()

    def get(self, key):
        with self.cond:
            item = self.items.get(key)
            if item is not None and key in self.others:
                self.others.move_to_end(key)
            return item

    def ready(self, keys) -> bool:
        with self.cond:
            return all(k in self.items for k in keys)

    def want(self, keys) -> list:
        """What the window shows now and next, most urgent first. Returns the pictures let go to make room, closed."""
        keys = list(keys)
        with self.cond:
            if self._order(keys):
                self.cond.notify_all()
            gone = self._trim(set(keys))
        for item in gone:
            item.close()
        return gone

    def now(self, key):
        """Made right here should it not be there yet: her very first frame, before the window is shown."""
        item = self.get(key)
        if item is not None:
            return item
        item = self.make(key)
        if key in self.pinned_set:
            self.on_resident(item)
        with self.cond:
            spare = self.items.get(key)  # a decoding thread was quicker
            if spare is None:
                self._keep(key, item)
                self._order(self.queue)
        if spare is not None:
            item.close()  # made here and never handed out
            return spare
        return item

    def reset(self, make: Callable):
        """Everything again with another maker (her new size): what was made goes, the resident ones come again."""
        with self.cond:
            self.make = make
            self.generation += 1
            gone = list(self.items.values())
            self.items.clear()
            self.others.clear()
            self.failed.clear()
            self._order([])
            self.cond.notify_all()
        for item in gone:
            item.close()

    def close(self):
        with self.cond:
            self.stopped = True
            self.cond.notify_all()
        for t in self.threads:
            if t.is_alive():
                t.join(timeout=2.0)
        with self.cond:
            gone = list(self.items.values())
            self.items.clear()
            self.others.clear()
        for item in gone:
            item.close()

    def nbytes(self) -> tuple[int, int]:
        """Bytes of the resident pictures and of the others, decoded."""
        with self.cond:
            res = sum(i.nbytes for k, i in self.items.items() if k in self.pinned_set)
            return res, sum(i.nbytes for i in self.items.values()) - res

    # ------------------------------------------------------------ inside (with self.cond held)

    def _order(self, urgent) -> bool:
        """The queue: the urgent ones, then the resident ones not made yet. True when it changed."""
        self.urgent = set(urgent)
        queue = [k for k in urgent if k not in self.items]
        queue += [k for k in self.pinned if k not in self.items and k not in queue]
        if queue == self.queue:
            return False
        self.queue = queue
        return True

    def _keep(self, key, item):
        self.items[key] = item
        if key not in self.pinned_set:
            self.others[key] = True
            self.others.move_to_end(key)

    def _trim(self, keep: set) -> list:
        gone = []
        over = len(self.others) - self.extra
        for key in list(self.others):
            if over <= 0:
                break
            if key in keep:
                continue
            del self.others[key]
            gone.append(self.items.pop(key))
            over -= 1
        return gone

    def _next(self):
        t = self.clock()
        for key in self.queue:
            if key not in self.items and key not in self.busy and t >= self.failed.get(key, 0.0):
                return key
        return None

    # ------------------------------------------------------------ the decoding threads

    def _run(self):
        try:
            self.on_thread()
        except Exception as e:  # noqa: BLE001  a priority that cannot be had is no reason to stop
            print("pet decode thread:", repr(e), flush=True)
        was_urgent = None
        while True:
            with self.cond:
                key = None
                while not self.stopped:
                    key = self._next()
                    if key is not None:
                        break
                    waits = [w for k, w in self.failed.items() if k in self.queue and k not in self.items]
                    self.cond.wait(max(0.05, min(waits) - self.clock()) if waits else None)
                if self.stopped:
                    return
                make, generation = self.make, self.generation
                self.busy.add(key)
                urgent = key in self.urgent
            if urgent != was_urgent:
                was_urgent = urgent
                try:
                    self.on_urgency(urgent)
                except Exception as e:  # noqa: BLE001
                    print("pet decode thread:", repr(e), flush=True)
            try:
                item = make(key)
            except Exception as e:  # noqa: BLE001  gone, locked by a virus scanner for a moment, out of memory
                with self.cond:
                    self.busy.discard(key)
                    if generation != self.generation:  # made the old way (a size gone by): the new way may work
                        continue
                    self.failed[key] = self.clock() + RETRY_AFTER
                    first = key not in self.said
                    self.said.add(key)
                if first:
                    print("pet picture:", Path(key[0]).name, repr(e), flush=True)
                continue
            if key in self.pinned_set and generation == self.generation:  # kept in memory before it is handed out
                try:
                    self.on_resident(item)
                except Exception as e:  # noqa: BLE001
                    print("pet keep in memory:", repr(e), flush=True)
            with self.cond:
                self.busy.discard(key)
                stale = generation != self.generation or self.stopped or key in self.items
                if not stale:
                    self.failed.pop(key, None)
                    self._keep(key, item)  # room is made by the window's thread (want), which may be showing one
                    self.queue = [k for k in self.queue if k != key]
            if stale:
                item.close()  # made here and never handed out: safe to close on this thread


PAUSED = object()


class FrameStats:
    """Frames that should have been on the screen and never were: within a state's run, a step that came after
    another one than the one before it; and steps a state had played already by the time its first frame came up.
    Every LOG_EVERY seconds with any lost, a line in data/pet.log (also at the end)."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter, every: float = LOG_EVERY):
        self.clock, self.every = clock, every
        self.since = clock()
        self.key, self.step, self.at = None, -1, 0.0
        self.shown = self.lost = self.waited = 0
        self.worst = 0.0  # the longest time between two frames of one state, ms

    def frame(self, key, step: int, frames: int, loop: bool, duration: float):
        t = self.clock()
        self.shown += 1
        if key == self.key:
            d = step - self.step
            if d < 0 and loop:
                d += frames
            if d > 1:
                self.lost += d - 1
            gap = (t - self.at) * 1000
            if gap > self.worst and d > 0:
                self.worst = gap
        elif step > 0 and self.key is not PAUSED:
            self.lost += step
        self.key, self.step, self.at = key, step, t
        self.maybe_say()

    def not_ready(self):
        self.waited += 1

    def pause(self):
        """She is hidden (a full-screen app): the next frame starts a new count, nothing was lost."""
        self.key = PAUSED

    def maybe_say(self, force: bool = False) -> str | None:
        t = self.clock()
        if not force and t - self.since < self.every:
            return None
        line = None
        if self.lost or self.waited:
            line = (f"pet frames: {self.shown} shown, {self.lost} lost, {self.waited} waits for a picture, "
                    f"longest gap {self.worst:.0f} ms in the last {t - self.since:.0f} s")
            print(line, flush=True)
        self.since, self.shown, self.lost, self.waited, self.worst = t, 0, 0, 0, 0.0
        return line
