"""Windows: the pet gets the processor when a frame is due and keeps her pictures in memory, however busy the
computer is.

- Her threads go first: the process in the "above normal" class, the window's thread (it shows the frames) and the
  beat's (it wakes it) highest in it, the polling one's a little lower, the decoder's as high while the window
  waits for a picture and as low as other programs' while it only fills the resident ones (after a start: some
  seconds of one processor that a small office PC should not lose to her). She uses next to nothing
  of the processor (a frame is a fraction of a millisecond; the decoder works only while a move she has not played
  for a while comes up), so this costs other programs nothing they would notice; what it buys is that a busy
  computer no longer makes her wait. With twice as many busy programs as processors, Windows lifts starved ones
  above everything for a moment now and then: in the normal class that held her up for 150 ms some ten times a
  minute, in this one twice.
- Windows 11 slows down processes it judges in the background (EcoQoS, "efficiency mode", which a window that never
  takes the focus is) and may stretch their timers: switched off for this process.
- The pictures that stay decoded for good (frames.resident) are locked into memory: when memory runs short, Windows
  takes the pages of a program not used for a while away first, and her next frame from them would wait for the
  disk. Locking needs a bigger working set, asked for as the locked pictures come in.
Every call may fail (an older Windows, a policy): the pet then just runs as before, and says so once in pet.log."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import threading

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

THREAD_PRIORITY_LOWEST, THREAD_PRIORITY_ABOVE_NORMAL, THREAD_PRIORITY_HIGHEST = -2, 1, 2
THREAD_PRIORITY_TIME_CRITICAL = 15
ABOVE_NORMAL_PRIORITY_CLASS = 0x8000
PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS ProcessPowerThrottling
THROTTLE_EXECUTION_SPEED, THROTTLE_IGNORE_TIMER_RESOLUTION = 0x1, 0x4
QUOTA_LIMITS_HARDWS_MIN_DISABLE, QUOTA_LIMITS_HARDWS_MAX_DISABLE = 0x2, 0x8  # both limits soft
LOCK_SLACK = 48 << 20  # working set kept above what is locked: the rest of the pet (Python, GDI+, the other pictures)


class POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", W.ULONG), ("ControlMask", W.ULONG), ("StateMask", W.ULONG)]


def _sig(name, restype, *argtypes):
    f = getattr(kernel32, name)
    f.restype, f.argtypes = restype, list(argtypes)
    return f


GetCurrentThread = _sig("GetCurrentThread", W.HANDLE)
GetCurrentProcess = _sig("GetCurrentProcess", W.HANDLE)
SetThreadPriority = _sig("SetThreadPriority", W.BOOL, W.HANDLE, ctypes.c_int)
SetPriorityClass = _sig("SetPriorityClass", W.BOOL, W.HANDLE, W.DWORD)
VirtualLock = _sig("VirtualLock", W.BOOL, ctypes.c_void_p, ctypes.c_size_t)
VirtualUnlock = _sig("VirtualUnlock", W.BOOL, ctypes.c_void_p, ctypes.c_size_t)
GetProcessWorkingSetSize = _sig("GetProcessWorkingSetSize", W.BOOL, W.HANDLE, ctypes.POINTER(ctypes.c_size_t),
                                ctypes.POINTER(ctypes.c_size_t))
SetProcessWorkingSetSizeEx = _sig("SetProcessWorkingSetSizeEx", W.BOOL, W.HANDLE, ctypes.c_size_t, ctypes.c_size_t,
                                  W.DWORD)
try:  # Windows 8+
    SetProcessInformation = _sig("SetProcessInformation", W.BOOL, W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD)
except AttributeError:
    SetProcessInformation = None

_said: set[str] = set()


def say_once(what: str):
    if what not in _said:
        _said.add(what)
        print("pet keep-up:", what, flush=True)


def decoder_priority(urgent: bool) -> bool:
    """The decoding thread: above other programs only for a picture the window is waiting for (the class is above
    normal: LOWEST in it is what an ordinary program's thread has)."""
    return thread_priority(THREAD_PRIORITY_ABOVE_NORMAL if urgent else THREAD_PRIORITY_LOWEST, "decoding")


def thread_priority(level: int, who: str) -> bool:
    """This thread's priority (call it on the thread itself)."""
    if SetThreadPriority(GetCurrentThread(), level):
        return True
    say_once(f"no higher priority for the {who} thread (error {ctypes.get_last_error()})")
    return False


def process_priority() -> bool:
    if SetPriorityClass(GetCurrentProcess(), ABOVE_NORMAL_PRIORITY_CLASS):
        return True
    say_once(f"no higher priority for the pet (error {ctypes.get_last_error()})")
    return False


def no_throttling() -> bool:
    """No EcoQoS for this process: full speed, and its timers kept as asked, while it is in the background."""
    if SetProcessInformation is None:
        return False
    for mask in (THROTTLE_EXECUTION_SPEED | THROTTLE_IGNORE_TIMER_RESOLUTION, THROTTLE_EXECUTION_SPEED):
        state = POWER_THROTTLING_STATE(1, mask, 0)  # controlled by us, and off
        if SetProcessInformation(GetCurrentProcess(), PROCESS_POWER_THROTTLING, ctypes.byref(state),
                                 ctypes.sizeof(state)):
            return True
    # Windows 10 before 1709 has no such setting: nothing slows the pet down there either
    return False


class Locker:
    """Locks pictures into memory, raising the working set as it goes. Thread-safe: the decoder locks, the window's
    thread unlocks (a picture is closed only there)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.locked = 0
        self.failed = False

    def _room_for(self, nbytes: int) -> bool:
        lo, hi = ctypes.c_size_t(), ctypes.c_size_t()
        if not GetProcessWorkingSetSize(GetCurrentProcess(), ctypes.byref(lo), ctypes.byref(hi)):
            return False
        need = self.locked + nbytes + LOCK_SLACK
        if lo.value >= need:
            return True
        grow = max(need, lo.value + (32 << 20))
        return bool(SetProcessWorkingSetSizeEx(GetCurrentProcess(), grow, max(hi.value, grow + (64 << 20)),
                                               QUOTA_LIMITS_HARDWS_MIN_DISABLE | QUOTA_LIMITS_HARDWS_MAX_DISABLE))

    def keep(self, address: int, nbytes: int) -> bool:
        """True when the bytes are locked (unlock them with let_go before they are freed)."""
        with self.lock:
            if self.failed or not address or nbytes <= 0:
                return False
            if not self._room_for(nbytes) or not VirtualLock(address, nbytes):
                self.failed = True  # once is enough: without it the pictures still stay decoded, only not locked
                say_once(f"pictures not locked in memory (error {ctypes.get_last_error()}, {self.locked >> 20} MB "
                         "locked so far)")
                return False
            self.locked += nbytes
            return True

    def let_go(self, address: int, nbytes: int):
        with self.lock:
            VirtualUnlock(address, nbytes)
            self.locked = max(0, self.locked - nbytes)
