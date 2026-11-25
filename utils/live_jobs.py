"""The background jobs that are running now, so unregister() (and a new job asking "may I start?") can see all of them.

Every job (a bulk download, a prepare, a delete scan or run) owns ONE cancel Event, made for it and never shared. Nothing
clears it: a job that has not noticed its cancel yet still sees it set, however many jobs started since. spawn() starts the
job's daemon thread and keeps the job in a registry until that thread's function returns, so busy() is true exactly while an
earlier job's thread is still alive (a cancelled job whose operator already ended included).

The modal operators' window timers are kept here too: Blender frees a running modal when its class is unregistered without
calling cancel(), so unregister() has to remove their timers itself (shutdown()).

Worker threads only ever touch the Events. add_timer/remove_timer/shutdown are for the main thread.
"""

import threading
import time

_lock = threading.Lock()
_live = {}  # id -> Live
_timers = []  # (window manager name, timer)

STILL_STOPPING = "Still stopping the previous job. Try again in a moment"


class Live:
    __slots__ = ("name", "event", "thread")

    def __init__(self, name, event):
        self.name, self.event, self.thread = name, event, None


def spawn(name, event, target, *args):
    """Start target(*args) on a daemon thread called `name` and keep it registered until it returns. `event` is the job's
    own cancel Event. Returns the Live record (.thread is the thread)."""
    live = Live(name, event)

    def run():
        try:
            target(*args)
        finally:
            with _lock:
                _live.pop(id(live), None)

    live.thread = threading.Thread(target=run, name=name, daemon=True)
    with _lock:
        _live[id(live)] = live
    try:
        live.thread.start()
    except BaseException:
        with _lock:
            _live.pop(id(live), None)
        raise
    return live


def busy():
    """Is the thread of any earlier job still running?"""
    with _lock:
        return bool(_live)


def idle(cls, context):
    """The poll() of every operator that starts a job: false (with the reason as its tooltip) while an earlier job's thread
    is still stopping, and while anything else (Fetch included) shows progress."""
    if busy():
        try:
            cls.poll_message_set(STILL_STOPPING)
        except Exception:
            pass
        return False
    return context.window_manager.pha_props.progress_total == 0


def names():
    with _lock:
        return sorted(live.name for live in _live.values())


def cancel_events():
    """Set the cancel Event of every live job. Safe from any thread."""
    with _lock:
        events = [live.event for live in _live.values()]
    for event in events:
        event.set()


def join_all(timeout=1.0):
    """Wait up to `timeout` seconds in total for the live threads to end (they stop within ~0.1 s of their Event)."""
    end = time.monotonic() + timeout
    with _lock:
        threads = [live.thread for live in _live.values()]
    for t in threads:
        left = end - time.monotonic()
        if left <= 0:
            break
        if t is not None and t is not threading.current_thread():
            t.join(left)


# --- Window timers --------------------------------------------------------------------------------------------


def add_timer(wm, window, interval=0.1):
    """wm.event_timer_add(), remembered so shutdown() can remove it."""
    timer = wm.event_timer_add(interval, window=window)
    _timers.append((wm.name, timer))
    return timer


def remove_timer(wm, timer):
    """Remove a timer made by add_timer. Never raises."""
    _timers[:] = [t for t in _timers if t[1] is not timer]
    try:
        wm.event_timer_remove(timer)
    except Exception:
        pass


def shutdown(wait=1.0):
    """Unregistering: cancel every live job, remove every window timer that is left, and give the threads a moment to end.
    Main thread."""
    cancel_events()
    timers, _timers[:] = list(_timers), []
    if timers:
        import bpy

        for name, timer in timers:
            wm = bpy.data.window_managers.get(name)
            if wm is not None:
                try:
                    wm.event_timer_remove(timer)
                except Exception:
                    pass
    join_all(wait)
