"""
Records what the bot was running whenever the event loop stalls.

The loop stamps a heartbeat. A separate thread notices when it goes stale and
samples the main thread's stack until the loop moves again, then emits one
`loop_stall` line. Only file names, line numbers and function names are logged,
never values.

Reading a line:
  stacks    where the main thread was, innermost call first, with sample counts
  idle      samples where the loop was only waiting, so its own code was not at fault
  threads   bot code running in other threads at the time
  late_ms   how late the watcher itself ran; near blocked_ms means the whole
            process was starved (no CPU, or one call holding the interpreter)
  gc_ms     time spent in garbage collection
"""

import gc
import os
import sys
import threading
import time
from collections import Counter

from Helpers import telemetry

BEAT_S = 0.1
CHECK_S = 0.05
THRESHOLD_S = 0.25
MAX_FRAMES = 10
MAX_STACKS = 3

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep
_SITE = "site-packages" + os.sep


def _in_bot(path: str) -> bool:
    return path.startswith(_ROOT) and _SITE not in path


def _short(path: str) -> str:
    if _in_bot(path):
        path = path[len(_ROOT):]
    elif _SITE in path:
        path = path.rsplit(_SITE, 1)[1]
    else:
        path = os.path.basename(path)
    return path.replace(os.sep, "/")


def describe(frame) -> tuple[str, ...]:
    """The two innermost calls plus every call in the bot's own code."""
    lines = []
    depth = 0
    while frame is not None and len(lines) < MAX_FRAMES:
        path = frame.f_code.co_filename
        if depth < 2 or _in_bot(path):
            lines.append(f"{_short(path)}:{frame.f_lineno} {frame.f_code.co_name}")
        depth += 1
        frame = frame.f_back
    return tuple(lines)


def _bot_call(frame) -> str | None:
    while frame is not None:
        if _in_bot(frame.f_code.co_filename):
            return f"{_short(frame.f_code.co_filename)}:{frame.f_lineno} {frame.f_code.co_name}"
        frame = frame.f_back
    return None


class _Samples:
    """What was seen between two heartbeats."""

    def __init__(self):
        self.stacks = Counter()
        self.threads = Counter()
        self.idle = 0
        self.late_s = 0.0
        self.gc_s = 0.0


class StallWatch:
    def __init__(self):
        self._stop = threading.Event()
        self._thread = None
        self._handle = None
        self._loop = None
        self._loop_thread = None
        self._last = 0.0
        self._samples = _Samples()
        self._finished = []
        self._gc_started = None

    def start(self, loop) -> None:
        """Call from the event loop."""
        self._loop = loop
        self._loop_thread = threading.get_ident()
        self._last = time.perf_counter()
        self._handle = loop.call_later(BEAT_S, self._beat)
        gc.callbacks.append(self._on_gc)
        self._thread = threading.Thread(target=self._watch, name="stall-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._handle:
            self._handle.cancel()
        if self._on_gc in gc.callbacks:
            gc.callbacks.remove(self._on_gc)

    def _beat(self) -> None:
        now = time.perf_counter()
        blocked = now - self._last - BEAT_S
        samples, self._samples = self._samples, _Samples()
        self._last = now
        if blocked >= THRESHOLD_S:
            self._finished.append((blocked, samples))
        self._handle = self._loop.call_later(BEAT_S, self._beat)

    def _on_gc(self, phase, info) -> None:
        if phase == "start":
            self._gc_started = time.perf_counter()
        elif self._gc_started is not None:
            self._samples.gc_s += time.perf_counter() - self._gc_started
            self._gc_started = None

    def _watch(self) -> None:
        woke = time.perf_counter()
        while not self._stop.wait(CHECK_S):
            now = time.perf_counter()
            late, woke = now - woke - CHECK_S, now
            try:
                self._samples.late_s = max(self._samples.late_s, late)
                if now - self._last - BEAT_S >= THRESHOLD_S:
                    self._sample()
                while self._finished:
                    self._emit(*self._finished.pop(0))
            except Exception:
                pass  # diagnostics must never take the watcher down

    def _sample(self) -> None:
        samples = self._samples
        frames = sys._current_frames()
        main = frames.pop(self._loop_thread, None)
        frames.pop(threading.get_ident(), None)
        if main is None:
            return
        if main.f_code.co_name == "select":
            samples.idle += 1
        else:
            samples.stacks[describe(main)] += 1
        for frame in frames.values():
            call = _bot_call(frame)
            if call:
                samples.threads[call] += 1

    def _emit(self, blocked: float, samples: _Samples) -> None:
        telemetry.emit({
            "type": "loop_stall",
            "blocked_ms": round(blocked * 1000),
            "stacks": [{"n": n, "at": list(stack)} for stack, n in samples.stacks.most_common(MAX_STACKS)],
            "idle": samples.idle,
            "threads": [call for call, _ in samples.threads.most_common(5)],
            "late_ms": round(samples.late_s * 1000),
            "gc_ms": round(samples.gc_s * 1000),
        })
