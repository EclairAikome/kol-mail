"""macOS: the pet in a borderless, transparent, always-on-top Tk window.

Tk takes the mouse, the menu and the bubble; the frames are shown by Core Animation layers under Tk's own picture
(macdraw.py), because Tk 9 cannot draw anything see-through on a Mac: a transparent pixel comes out black and the
last frame stays behind the new one. uv's and Homebrew's Pythons come with Tk 9, python.org's with Tk 8.6. Should the
layers not come up, Tk 8.6 still draws her itself (below); Tk 9 gives up (exit code 4) and the app keeps using
Notification Center, as when Tk is missing altogether and main.py's import fails.

Her size is 小, 中 or 大 (her menu, or the settings page), as on Windows: the window and the layers change size and
Core Animation scales the frames; Tk alone (no layers) shows her at 中 only. Which frame shows follows the clock, as
on Windows, about 60 times a second. Pictures hold five frames each: a tall one takes long to decode. They are
decoded on a thread of their own, ahead of when they are needed, and the ones every move starts with stay decoded
(frames.py); macdraw.keep_up keeps App Nap away and her main thread first in line.

She and her bubble stay over every app's windows and on every Space, full-screen apps' included: macdraw.keep_in_front
once Tk has mapped each window (Tk's own -topmost does not last on a window without a frame), and the app an
accessory one (macdraw.without_dock_icon, checked again with every poll: Tk makes it a regular app once). Tk knows the
size of the first screen only, so where she may stand and where her bubble goes come from macdraw.screens()."""

from __future__ import annotations

import collections
import fcntl
import os
import time
import tkinter as tk
import webbrowser
from pathlib import Path

from . import frames, macdraw, place
from .brain import ONE_OFF, Brain
from .client import Client, own_page
from .sprites import NO_ROOM, Sprites

CREAM, NAVY, INK, MUTED = "#FFFBF4", "#283070", "#1E2233", "#5A6075"
DRAG_THRESHOLD = 4
UNSUPPORTED = 4  # main.UNSUPPORTED: this Mac cannot show the pet, the app uses Notification Center
WINDOW_TITLE = f"KOL Mail pet {os.getpid()}"  # how macdraw finds Tk's window; never shown (no title bar)
BUBBLE_TITLE = f"KOL Mail pet bubble {os.getpid()}"  # and each bubble's, numbered: a closed one may linger a moment


RETRY_AFTER = 30.0  # seconds before a picture that could not be read is tried again
SIZES = (("小", 0.75), ("中", 1.0), ("大", 1.25))  # as petfeed.SCALES and the Windows menu
STRIP_BUDGET = 64 << 20  # bytes of decoded pictures kept at the least (see picture_budget)
OWN_CHOICE_HOLDS = 6.0  # seconds a size picked in her menu wins over the app's answers (one may have left before it)


class Pictures:
    """The pictures used last, up to `budget` bytes in memory (Tk keeps 4 bytes a pixel; five frames of her are
    6.3 MB at two pixels a point). The two newest always stay, as a frame may need a clip and the props on top of it. A picture that cannot
    be read is said once and tried again RETRY_AFTER later; until then asking for it fails at once (OSError).
    Tk photo images by default; macdraw strips with their own loader, size and release."""

    def __init__(self, budget: int, load=lambda path: tk.PhotoImage(file=str(path)),
                 weight=lambda img: img.width() * img.height() * 4, drop=lambda img: None):
        self.budget, self.load, self.weight, self.drop = budget, load, weight, drop
        self.items: collections.OrderedDict = collections.OrderedDict()  # path -> picture
        self.failed: dict = {}  # path -> when to try it again

    def get(self, path):
        img = self.items.get(path)
        if img is None:
            if time.monotonic() < self.failed.get(path, 0.0):
                raise OSError(f"{path.name} could not be read a moment ago")
            try:
                img = self.load(path)
            except (tk.TclError, OSError) as e:
                if path not in self.failed:
                    print("pet picture:", path.name, e, flush=True)
                self.failed[path] = time.monotonic() + RETRY_AFTER
                raise
            self.failed.pop(path, None)
            self.items[path] = img
            while len(self.items) > 2 and sum(self.weight(i) for i in self.items.values()) > self.budget:
                self.drop(self.items.popitem(last=False)[1])
        self.items.move_to_end(path)
        return img


def picture_budget(sprites: Sprites) -> int:
    """For Tk's own drawing (no layers): room for every picture of the state that plays the most of them round and round, and two more (a state's
    pictures stay while the next one's come in), at least STRIP_BUDGET: no picture is decoded again while a state
    loops. A one-off move (a dance of 50 pictures) plays its pictures one after the other once: it needs only the
    one it is at. Decoded, a picture of five frames at two pixels a point is 7.9 MB (4 bytes a pixel and its alpha)."""
    band = max(sprites.cell_of(st)[0] * sprites.cell_of(st)[1] * min(st.layer.per, st.frames) * 5
               for st in sprites.states.values())
    return max(STRIP_BUDGET, (sprites.pictures_at_once(skip=ONE_OFF) + 2) * band)


def single_instance(data: Path, port: int) -> bool:
    handle = open(data / f"pet-{port}.lock", "w")  # kept open (and locked) for the life of the process
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    single_instance.handle = handle
    return True


class PetApp:
    def __init__(self, sprites: Sprites, port: int, boot: str, settings: dict, outfits: list[tuple[str, str]] = ()):
        self.sprites, self.settings = sprites, dict(settings)
        self.outfits = list(outfits)  # (folder, name) of each outfit in her menu
        self.brain = Brain(lambda s: sprites.get(s).loop_ms, boot, outfit=self.settings.get("pet") or "",
                           shows="show" in sprites.states)
        self.client = Client(port, on_start=lambda: macdraw.thread_qos(macdraw.QOS_USER_INITIATED, "polling"))
        root = self.root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.wm_attributes("-topmost", True)
        root.wm_attributes("-transparent", True)
        root.config(bg="systemTransparent")
        self.layers: macdraw.Layers | None = None  # set in run(); None: Tk draws her (Tk 8.6 only)
        budget = picture_budget(sprites)
        self.resident = frames.resident(sprites)  # pictures kept decoded for good (frames.py)
        resident = set(self.resident)
        cells = {path: sprites.cell_of(st)  # a move's frames with room round the cell are bigger
                 for st in sprites.states.values() if st.room != NO_ROOM for path in st.layer.bands}
        self.strips = frames.Loader(
            lambda key: macdraw.Strip(key[0], cells.get(key[0], sprites.cell), key[1], sprites.density,
                                      keep=key in resident),
            self.resident, frames.room(sprites, self.resident, ONE_OFF),
            on_urgency=macdraw.decoder_qos, start=False)
        self.stats = frames.FrameStats()
        self.told_memory = False
        self.shown_strips = ()  # (strip, x, y) of the frame and the props on screen: which pixels are see-through
        self.shown_room = NO_ROOM  # the room round the cell of the frame on screen, in pixels of the pictures
        self.room = NO_ROOM  # the room the window has round her now, in points (her move: sprites.py)
        self.pictures = Pictures(budget)  # Tk's own, should the layers not come up
        self.part_maps = Pictures(16 << 20)
        self.image = tk.PhotoImage(width=sprites.size[0], height=sprites.size[1])  # Tk's own drawing, at 中
        self.label = tk.Label(root, image=self.image, bg="systemTransparent", bd=0, highlightthickness=0)
        self.label.pack(fill="both", expand=True)  # the whole window takes the mouse, at any size
        self.said: set[str] = set()  # what went wrong already, printed once each
        self.accessory, self.made_regular = False, 0  # see stay_accessory
        self.scale = float(self.settings.get("scale") or 1.0)  # back to 1.0 should the layers not come up
        self.own_choice_at = -OWN_CHOICE_HOLDS
        cw, ch = self.shown_size()
        x, y = self.settings.get("x"), self.settings.get("y")
        if x is None or y is None or not place.holder(self.screens(), int(x) + cw // 2, int(y) + ch // 2):
            x, y = root.winfo_screenwidth() - cw - 40, root.winfo_screenheight() - ch - 90  # above the Dock
        self.pos = (int(x), int(y))
        root.geometry(f"{cw}x{ch}+{self.pos[0]}+{self.pos[1]}")
        self.bubble_win: tk.Toplevel | None = None
        self.bubbles = 0  # bubbles shown so far: each one's window has a title of its own
        self.bubble_key = None
        self.shown, self.frame, self.started = "", -1, 0.0
        self.shown_key = None  # the state and the one-off move it belongs to
        self.press = None
        self.press_part = ""  # what the press touched, as she looked right then (60 frames a second: a tail moves)
        self.dragging = False
        self.last_x = None
        self.label.bind("<ButtonPress-1>", self.on_press)
        self.label.bind("<B1-Motion>", self.on_motion)
        self.label.bind("<ButtonRelease-1>", self.on_release)
        self.label.bind("<Motion>", self.on_hover)
        for button in ("<Button-2>", "<Button-3>", "<Control-Button-1>"):
            self.label.bind(button, self.on_menu)

    # ---------------------------------------------------------------- drawing

    def draw(self, force: bool = False):
        wanted = self.brain.state()
        name = self.sprites.resolve(wanted)
        key = (name, self.brain.oneshot)  # a new one-off, even the same reaction again, starts from its first frame
        if key != self.shown_key:
            self.shown_key, self.shown, self.started, self.frame = key, name, time.perf_counter(), -1
        st = self.sprites.states[name]
        once = bool(self.brain.oneshot) and self.brain.oneshot[0] == wanted
        step = st.frame_at((time.perf_counter() - self.started) * 1000, loop=not once)
        if step != self.frame or force:
            if self.layers:
                self.show_on_layers(st, step, loop=not once)
                return min(st.durations)
            cell = cw, ch = self.sprites.cell
            d = self.sprites.density  # Tk keeps every d-th pixel: her at 中, roughly
            try:
                path, x, y = st.layer.at(st.base_frame(step), self.sprites.cell_of(st))
                x, y = x + st.room[0], y + st.room[1]  # Tk alone keeps to her window: a move's room is cut off
                base = self.pictures.get(path)
                over = None
                if st.overlay:
                    path, ox, oy = st.overlay.at(st.over_frame(step), cell)
                    over = self.pictures.get(path)
            except (tk.TclError, OSError):  # a picture that cannot be read right now: the last frame stays
                return min(st.durations)
            self.frame = step
            # "set": the clip's frame replaces everything, transparency included; then the props go over it
            self.image.tk.call(self.image, "copy", base, "-from", x, y, x + cw, y + ch, "-to", 0, 0,
                               "-subsample", d, d, "-compositingrule", "set")
            if over is not None:
                x0, y0, x1, y1 = st.overlay.box or (0, 0, cw, ch)
                x0, y0 = x0 - x0 % d, y0 - y0 % d  # on a whole point, as the frame under them
                if x1 > x0 and y1 > y0:
                    self.image.tk.call(self.image, "copy", over, "-from", ox + x0, oy + y0, ox + x1, oy + y1,
                                       "-to", x0 // d, y0 // d, "-subsample", d, d, "-compositingrule", "overlay")
        return min(st.durations)

    def show_on_layers(self, st, step: int, loop: bool = True):
        """The frame on the Core Animation layers: the clip's cell, and the props' columns over it (the layers blend
        on the graphics card). Never decodes: while the decoder has not made a picture, the last frame stays. A move
        with room round the cell has the window grown by as much while it shows (set_room)."""
        cell = self.sprites.cell
        self.strips.want(frames.upcoming(self.sprites, st, step, loop))  # the decoder works on what is missing
        base_key, over_key = frames.keys_of(st, cell, step)
        try:
            _, x, y = st.layer.at(st.base_frame(step), self.sprites.cell_of(st))
            shown = [(self.strip(base_key), x, y)]
            if st.overlay:
                _, ox, oy = st.overlay.at(st.over_frame(step), cell)
                shown.append((self.strip(over_key), ox, oy))
            images = [strip.frame(sx, sy) for strip, sx, sy in shown]
        except OSError:  # not decoded yet, or cannot be read right now: the last frame stays
            if self.frame == -1:  # a move starts from its first frame once that is there, not halfway through
                self.started = time.perf_counter()
            self.stats.not_ready()
            return
        span = (0.0, 1.0)
        if len(shown) > 1:
            over = shown[1][0]
            span = (over.x0 / cell[0], (over.x0 + over.size[0]) / cell[0])
        with self.layers.together():  # the window grown (or back) and the frame that fills it: one change
            self.set_room(self.sprites.room_shown(st, self.shown_size()))
            self.layers.show(images[0], images[1] if len(images) > 1 else None, span)
        self.stats.frame(self.shown_key, step, st.frames, loop, st.durations[0])
        self.frame, self.shown_strips, self.shown_room = step, tuple(shown), st.room

    def set_room(self, room: tuple[int, int, int, int]):
        """The window with `room` (points: left, top, right, bottom) round her, her place and size unchanged, the
        layers as big as the window: her move's bigger frames fill it as hers fill her own."""
        if room == self.room:
            return
        w, h = self.shown_size()
        self.room = room
        self.root.geometry(f"{w + room[0] + room[2]}x{h + room[1] + room[3]}"
                           f"+{self.pos[0] - room[0]}+{self.pos[1] - room[1]}")
        self.root.update_idletasks()  # Tk resizes the NSWindow now, the layers follow
        if self.layers:
            self.layers.resize((w + room[0] + room[2], h + room[1] + room[3]))

    def strip(self, key) -> macdraw.Strip:
        item = self.strips.get(key)
        if item is None:
            raise OSError(f"{key[0].name} is not decoded yet")
        return item

    def make_now(self):
        """Her first frame, decoded right here before she shows (the decoder has not started yet)."""
        st = self.sprites.get(self.brain.state())
        for key in frames.first_pictures(self.sprites, st, 0, True):
            try:
                self.strips.now(key)
            except Exception as e:  # noqa: BLE001  out of memory, a broken file: she shows nothing new, and goes on
                print("pet picture:", key[0].name, repr(e), flush=True)

    def tell_memory(self):
        """Once, when every resident picture is in: how much they take, in data/pet.log."""
        if self.told_memory or not self.layers or not self.strips.ready(self.resident):
            return
        self.told_memory = True
        kept, others = self.strips.nbytes()
        print(f"pet pictures: {len(self.resident)} kept decoded ({kept >> 20} MB), {others >> 20} MB of others now",
              flush=True)

    def shown_size(self) -> tuple[int, int]:
        """Her window's size in points, at her size (小 中 大)."""
        return round(self.sprites.size[0] * self.scale), round(self.sprites.size[1] * self.scale)

    def to_picture(self, x: float, y: float) -> tuple[int, int]:
        """A point of her window as a pixel of her pictures."""
        k = self.sprites.density / self.scale
        return int(x * k), int(y * k)

    def solid_at(self, x: int, y: int) -> bool:
        """Whether the point (x, y) of her window (from her own corner, room or not) shows any of her or her props
        right now."""
        px, py = self.to_picture(x, y)
        px, py = px + self.shown_room[0], py + self.shown_room[1]
        return any(strip.alpha(sx + px, sy + py) for strip, sx, sy in self.shown_strips)

    def update_click_through(self):
        """With the layers, the window takes clicks only where she is: from the pixel under the pointer. Never in
        the middle of a press, so a drag that slips over a see-through pixel keeps going; a press whose release
        never came (Mission Control mid-drag) stops counting once no button is held."""
        if not self.layers or (self.press and self.layers.button_down()):
            return
        px, py = self.root.winfo_pointerxy()
        x, y = px - self.pos[0], py - self.pos[1]
        cw, ch = self.shown_size()
        left, top, right, bottom = self.room
        if -left <= x < cw + right and -top <= y < ch + bottom:
            self.layers.click_through(not self.solid_at(x, y))

    def tick(self):
        delay = 16
        try:
            delay = self.draw()
            self.update_click_through()
            self.update_bubble()
        except Exception as e:  # noqa: BLE001  without the next after() the pet would stand still for good
            print("pet tick error:", repr(e), flush=True)
        finally:
            self.root.after(max(8, min(int(delay / 2), 16)), self.tick)  # twice a frame: a late wake-up skips none

    def update_bubble(self):
        b = self.brain.bubble()
        key = (b.title, b.line1, b.line2, b.more, b.say, b.todo, b.buttons) if b else None
        if key == self.bubble_key:
            return
        self.bubble_key = key
        if self.bubble_win:
            self.bubble_win.destroy()
            self.bubble_win = None
        if not b:
            return
        w = self.bubble_win = tk.Toplevel(self.root)
        w.overrideredirect(True)
        frame = tk.Frame(w, bg=CREAM, highlightbackground=NAVY, highlightthickness=2, padx=12, pady=9,
                         cursor="arrow" if b.say and not b.tag else "pointinghand")
        frame.pack()
        title = b.title + (f"（又来了 {b.more} 封）" if b.more else "")
        rows = ((title, NAVY, ("PingFang SC", 13, "bold" if not b.say else "normal")),
                (b.line1, INK, ("PingFang SC", 13)), (b.line2, MUTED, ("PingFang SC", 12)))
        for text, color, font in rows:
            if text:
                lbl = tk.Label(frame, text=text, fg=color, bg=CREAM, font=font, wraplength=280, justify="left",
                               anchor="w")
                lbl.pack(fill="x")
                lbl.bind("<ButtonRelease-1>", self.on_bubble)
        if b.buttons:  # a to-do reminder: its answers side by side under the lines
            row = tk.Frame(frame, bg=CREAM)
            row.pack(fill="x", pady=(6, 0))
            for i, (_, label) in enumerate(b.buttons):
                btn = tk.Label(row, text=label, fg=NAVY, bg=CREAM, font=("PingFang SC", 12), padx=8, pady=2,
                               highlightbackground=NAVY, highlightthickness=1, cursor="pointinghand")
                btn.pack(side="left", padx=(0, 6))
                btn.bind("<ButtonRelease-1>", lambda e, i=i: self.on_button(i))
        frame.bind("<ButtonRelease-1>", self.on_bubble)
        w.update_idletasks()  # maps it: Tk has made its NSWindow now
        self.place_bubble()
        self.bubbles += 1
        name = f"{BUBBLE_TITLE} {self.bubbles}"
        w.title(name)
        self.keep_in_front(w, name, macdraw.TOPMOST + 1)  # over her head, not under it

    def place_bubble(self):
        """Above her head, on the screen she stands on."""
        w = self.bubble_win
        if not w:
            return
        bw, bh = w.winfo_reqwidth(), w.winfo_reqheight()
        cw, ch = self.shown_size()
        x, y = self.pos
        bx, by = place.bubble_at(self.screens(), (x, y, x + cw, y + ch), (bw, bh),
                                 x + cw // 2 - bw // 2, y + int(ch * 0.12) - bh)
        w.geometry(f"+{bx}+{by}")

    def screens(self) -> list[place.Screen]:
        """The screens there are now; should AppKit not say, the first one, the only one Tk knows."""
        try:
            found = macdraw.screens()
        except Exception as e:  # noqa: BLE001  ctypes and AppKit fail in many ways; Tk's own size still holds
            self.say_once("screens", e)
            found = []
        if found:
            return [place.Screen(f"screen {i}", rect, work, primary=i == 0) for i, (rect, work) in enumerate(found)]
        rect = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        return [place.Screen("screen 0", rect, rect, primary=True)]

    def keep_in_front(self, win: tk.Wm, title: str, level: int):
        """Tk's -topmost again, now that the window is mapped (it was cleared then), then the level and every Space
        through AppKit; without AppKit she is at least over the other windows of this Space. A window mapped again
        (wm deiconify) needs this again. With her this high, Tk 9 waits up to 20 ms for each new bubble to be its
        frontmost window (XMapWindow), which it is not until here: a frame may be shown twice."""
        win.wm_attributes("-topmost", False)
        win.wm_attributes("-topmost", True)
        try:
            macdraw.keep_in_front(macdraw.find_window(title), level)
        except Exception as e:  # noqa: BLE001  as in attach_layers: any failure means "Tk's -topmost only"
            self.say_once("keep in front" if win is self.root else "keep the bubble in front", e)

    def stay_accessory(self):
        """An accessory app from before she shows on; pet.log says the first time Tk made it a regular app again."""
        try:
            changed = macdraw.without_dock_icon()
        except Exception as e:  # noqa: BLE001  never in the way of the poll, which keeps her alive
            self.say_once("dock icon", e)
            return
        if changed and self.accessory:
            self.made_regular += 1
            if self.made_regular == 1:
                print("pet: Tk made this a regular app again, an accessory one once more", flush=True)
        self.accessory = True

    def say_once(self, what: str, e: Exception):
        if what not in self.said:
            self.said.add(what)
            print(f"pet {what}:", repr(e), flush=True)

    # ---------------------------------------------------------------- what a click touched

    def part_at(self, x: int, y: int) -> str:
        """The body part under (x, y) of the window (Tk's event coordinates: from its corner, room included)."""
        x, y = x - self.room[0], y - self.room[1]
        for path, px, py in self.sprites.part_lookups(self.shown, max(0, self.frame), *self.to_picture(x, y)):
            try:
                red = int(self.part_maps.get(path).get(px, py)[0])
            except (tk.TclError, OSError, IndexError, ValueError, TypeError):
                continue
            if red:  # the props on top first: the letter wins over the hand holding it
                return self.sprites.part_name(red)
        return ""

    # ---------------------------------------------------------------- events

    def poll(self):
        while not self.client.answers.empty():
            answer = self.client.answers.get_nowait()
            if answer is None:
                self.brain.on_offline()
            else:
                self.brain.on_poll(answer)
                self.settings = self.brain.settings or self.settings
                self.follow_size(self.settings.get("scale"))
        if not self.client.is_alive() and not self.brain.quit_reason:  # it would never hear "leave" again
            self.brain.quit_reason = "the polling thread died"
        if self.brain.quit_reason:
            self.root.after(2500 if self.brain.quit_reason == "hidden from the menu" else 0, self.root.destroy)
            return
        self.stay_accessory()
        self.tell_memory()
        self.root.after(250, self.poll)

    def open(self, url: str | None):
        if url and own_page(url, self.client.port):  # only ever the app's own page
            webbrowser.open(url)

    def on_hover(self, e):
        self.brain.on_hover()
        letter = not self.sprites.touchable or self.part_at(e.x, e.y) == "mail"
        self.label.config(cursor="pointinghand" if letter else "arrow")

    def on_press(self, e):
        self.press = (e.x_root, e.y_root, *self.pos)
        self.press_part = self.part_at(e.x, e.y) if self.sprites.touchable else ""
        self.dragging = False

    def on_motion(self, e):
        if not self.press:
            return
        dx, dy = e.x_root - self.press[0], e.y_root - self.press[1]
        if not self.dragging and max(abs(dx), abs(dy)) >= DRAG_THRESHOLD:
            self.dragging = True
        if self.dragging:
            self.brain.on_drag(e.x_root - (self.last_x if self.last_x is not None else e.x_root))
            self.last_x = e.x_root
            self.pos = (self.press[2] + dx, self.press[3] + dy)
            self.root.geometry(f"+{self.pos[0] - self.room[0]}+{self.pos[1] - self.room[1]}")
            self.place_bubble()  # the bubble follows the pet

    def on_release(self, e):
        if not self.press:
            return
        self.press, self.last_x = None, None
        if self.dragging:
            self.dragging = False
            self.brain.on_drop()
            self.client.save(x=self.pos[0], y=self.pos[1])
        elif not self.sprites.touchable:
            self.open(self.brain.on_click())
        else:
            self.open(self.brain.on_touch(self.press_part))
        self.update_bubble()

    def on_bubble(self, e):
        self.open(self.brain.on_bubble_click())
        self.update_bubble()

    def on_button(self, index: int):
        """A reminder's button: her answer goes to the app; "open" shows the item in the page instead."""
        answer = self.brain.on_button(index)
        if answer and answer[0] == "open":
            self.open(answer[1])
        elif answer:
            self.client.act(answer[1], answer[2])
        self.update_bubble()
        return "break"  # the click was the button's, not the bubble's as well

    def on_menu(self, e):
        self.build_menu().tk_popup(e.x_root, e.y_root)

    def build_menu(self) -> tk.Menu:
        if getattr(self, "menu", None):
            self.menu.destroy()
        m = self.menu = tk.Menu(self.root, tearoff=0)
        m.add_command(label="打开 KOL Mail", command=lambda: self.open(self.brain.url))
        muted = tk.BooleanVar(value=bool(self.settings.get("muted")))
        m.add_checkbutton(label="静音（来信只换动作，不弹气泡）", variable=muted, command=lambda: self.set_muted(muted.get()))
        size, outfit = tk.DoubleVar(value=self.scale), tk.StringVar(value=self.brain.outfit)
        self.menu_vars = (muted, size, outfit)  # Tk forgets a variable Python no longer holds
        if self.layers:  # Tk alone draws her at 中 only
            sizes = tk.Menu(m, tearoff=0)
            for label, value in SIZES:
                sizes.add_radiobutton(label=label, variable=size, value=value,
                                      command=lambda value=value: self.choose_size(value))
            m.add_cascade(label="大小", menu=sizes)
        if len(self.outfits) > 1:
            dress = tk.Menu(m, tearoff=0)
            for key, name in self.outfits:
                dress.add_radiobutton(label=name, variable=outfit, value=key,
                                      command=lambda key=key: self.choose_outfit(key))
            m.add_cascade(label="换装", menu=dress)
        m.add_separator()
        m.add_command(label="隐藏桌宠（在 KOL Mail 的设置里可以再打开）", command=self.hide)
        return m

    def set_muted(self, value: bool):
        self.settings["muted"] = value
        self.client.save(muted=value)
        if value:
            self.brain.dismiss_bubble()
            self.update_bubble()

    def choose_size(self, scale: float):
        self.own_choice_at = time.monotonic()
        self.resize(scale)
        self.client.save(scale=scale, x=self.pos[0], y=self.pos[1])

    def choose_outfit(self, key: str):
        if key != self.brain.outfit:  # the app starts her again in it once it has saved the choice
            self.client.save(pet=key)

    def follow_size(self, scale):
        """A size chosen on the settings page. Not in the middle of a drag, and not right after one picked in her
        menu: an answer that left the app before that save would undo it for two seconds."""
        if (self.layers and isinstance(scale, (int, float)) and scale > 0 and scale != self.scale
                and not self.dragging and time.monotonic() - self.own_choice_at > OWN_CHOICE_HOLDS):
            self.resize(float(scale))
            self.client.save(x=self.pos[0], y=self.pos[1])  # her feet stayed: her corner moved

    def resize(self, scale: float, keep_feet: bool = True):
        """小 中 大: the window and the layers at the new size, her feet where they were."""
        old_w, old_h = self.shown_size()
        self.scale = scale if self.layers else 1.0
        w, h = self.shown_size()
        if keep_feet:
            self.pos = (self.pos[0] + old_w // 2 - w // 2, self.pos[1] + old_h - h)
        self.room = NO_ROOM  # her own size first: a move's room comes back at its size with the next frame
        self.root.geometry(f"{w}x{h}+{self.pos[0]}+{self.pos[1]}")
        if self.layers:
            self.root.update_idletasks()  # Tk resizes the NSWindow now, the layers follow
            self.layers.resize((w, h))
        self.place_bubble()
        self.draw(force=True)

    def hide(self):
        self.client.save(enabled=False)
        self.brain.quit_reason = "hidden from the menu"
        self.root.withdraw()
        if self.bubble_win:
            self.bubble_win.destroy()
            self.bubble_win = None

    def attach_layers(self) -> bool:
        """Map the window unseen (alpha 0: Tk 9 would flash a black box) and put the layers in it. Tk gives the
        NSWindow its title only once mapped, and the title is how macdraw finds it. False: no pet on this Mac."""
        self.stay_accessory()  # before she shows: only then do full-screen Spaces take her
        self.root.wm_attributes("-alpha", 0.0)
        self.root.deiconify()
        self.root.update()
        self.stay_accessory()  # Tk may have made it a regular app again meanwhile
        self.root.title(WINDOW_TITLE)
        try:
            self.layers = macdraw.Layers(WINDOW_TITLE, self.shown_size(), self.sprites.density)
        except Exception as e:  # noqa: BLE001  ctypes and AppKit fail in many ways; each one means "no layers"
            print("pet layers:", repr(e), "Tk", tk.TkVersion, flush=True)
            if tk.TkVersion >= 9:  # Tk 9 by itself shows a black box with trails: rather no pet at all
                return False
            if self.scale != 1.0:
                self.resize(1.0)  # Tk draws her at 中 only
        self.keep_in_front(self.root, WINDOW_TITLE, macdraw.TOPMOST)
        return True

    def run(self) -> int:
        try:
            macdraw.keep_up()
        except Exception as e:  # noqa: BLE001  without it she runs as before, only less sure to keep up
            print("pet keep-up:", repr(e), flush=True)
        if not self.attach_layers():
            self.root.destroy()
            return UNSUPPORTED
        if self.layers:
            self.make_now()
            self.strips.start()  # the rest on the decoding thread, what she shows first first
        self.draw(force=True)
        self.root.wm_attributes("-alpha", 1.0)
        self.client.start()
        self.root.after(16, self.tick)
        self.root.after(250, self.poll)
        self.root.mainloop()
        self.client.stopped.set()
        self.strips.close()
        self.stats.maybe_say(force=True)
        return 0


def run(port: int, boot: str, settings: dict, sprites: Sprites, outfits: list[tuple[str, str]] = ()) -> int:
    app = PetApp(sprites, port, boot, settings, outfits)
    code = app.run()
    print("pet stopped:", app.brain.quit_reason if code == 0 else "this Mac cannot show it", flush=True)
    return code
