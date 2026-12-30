import queue
import threading
from dataclasses import dataclass, field
from datetime import datetime

import objc
from Foundation import NSDate, NSDistributedNotificationCenter, NSObject, NSRunLoop


@dataclass(frozen=True, slots=True)
class MusicEvent:
    state: str
    name: str | None = None
    artist: str | None = None
    album: str | None = None
    duration: float = 0
    at: datetime = field(default_factory=datetime.now)


class _Observer(NSObject):
    @objc.python_method
    def initWithQueue_(self, q: queue.SimpleQueue[MusicEvent]):
        self = objc.super(_Observer, self).init()
        if self is None:
            return None
        self._queue = q
        return self

    def handleNotification_(self, notification):
        info = notification.userInfo()
        if not info:
            return
        state = str(info.get("Player State", ""))
        name = info.get("Name")
        artist = info.get("Artist")
        album = info.get("Album")
        try:
            duration = float(info.get("Total Time") or 0) / 1000
        except (TypeError, ValueError):
            duration = 0
        self._queue.put(MusicEvent(
            state=state,
            name=str(name) if name else None,
            artist=str(artist) if artist else None,
            album=str(album) if album else None,
            duration=duration,
        ))


class MusicEventThread(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.queue: queue.SimpleQueue[MusicEvent] = queue.SimpleQueue()
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()
        self.join(timeout=1)

    def run(self) -> None:
        observer = _Observer.alloc().initWithQueue_(self.queue)
        center = NSDistributedNotificationCenter.defaultCenter()
        center.addObserver_selector_name_object_(
            observer, objc.selector(observer.handleNotification_, signature=b"v@:@"),
            "com.apple.Music.playerInfo", None,
        )
        loop = NSRunLoop.currentRunLoop()
        try:
            while not self._stop_event.is_set():
                loop.runMode_beforeDate_("NSDefaultRunLoopMode", NSDate.dateWithTimeIntervalSinceNow_(0.5))
        finally:
            center.removeObserver_(observer)
