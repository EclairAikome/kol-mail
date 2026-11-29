"""Start the desktop pet: python -I -X utf8 pet/main.py --port 8765 --data <app data folder> --boot <id>

Started by the app (petfeed.Keeper), never by hand in normal use. Exit codes: 0 the pet left on purpose (switched
off, or it belongs to an older run of the app), 3 another pet already runs for this app, 4 this computer cannot show
one (no Tk, or a Mac with Tk 9 where the layers of pet/macdraw.py did not come up), anything else a crash."""

from __future__ import annotations

import argparse
import gc
import sys
import traceback
from pathlib import Path

sys.path[0] = str(Path(__file__).resolve().parent.parent)  # import pet.* and petfeed from the app folder

import petfeed  # noqa: E402
from pet import sprites as sprites_mod  # noqa: E402

ANOTHER, UNSUPPORTED = 3, 4


def dressed(root: Path, outfit: str) -> sprites_mod.Sprites:
    """Her pictures in that outfit; the default one should that one be gone or not add up (a later version took it
    away, a picture is missing). The pet still knows which one was chosen, so it does not leave for it in a loop."""
    try:
        return sprites_mod.load(root / outfit)
    except (OSError, ValueError) as e:
        if outfit == petfeed.DEFAULTS["pet"]:
            raise
        print(f"pet outfit {outfit} could not be read ({e!r}): the default one instead", flush=True)
        return sprites_mod.load(root / petfeed.DEFAULTS["pet"])


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--boot", default="")
    args = p.parse_args()
    settings = petfeed.load_settings(args.data / "pet.json")
    root = Path(__file__).resolve().parent
    sprites = dressed(root, settings["pet"])
    outfits = sprites_mod.outfits(root, petfeed.DEFAULTS["pet"])
    # Her frames come from the window's thread, the decoder's and the polling thread share the interpreter with it:
    # a thread that wants it back waits at most this long (Python's default is 5 ms, a third of a frame).
    sys.setswitchinterval(0.001)
    gc.freeze()  # what is loaded by now lives as long as she does: the collector need not look at it again
    if sys.platform == "win32":
        from pet import win
        if not win.single_instance(args.port):
            return ANOTHER
        return win.run(args.port, args.boot, settings, sprites, args.data, outfits)
    if sys.platform == "darwin":
        try:
            from pet import mac
        except ImportError as e:  # a Python without Tk: the app keeps using Notification Center
            print("no desktop pet:", e)
            return UNSUPPORTED
        if not mac.single_instance(args.data, args.port):
            return ANOTHER
        return mac.run(args.port, args.boot, settings, sprites, outfits)
    print("no desktop pet on", sys.platform)
    return UNSUPPORTED


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001  the traceback goes to data/pet.log for whoever looks into it
        traceback.print_exc()
        sys.exit(1)
