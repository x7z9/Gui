"""
FoamFlow Studio — in-process publish/subscribe bus.

One object, many subscribers: server-side jobs publish lines/metrics, every
connected browser tab subscribes over a websocket. Kept tiny on purpose
(thread-safe list of asyncio queues) so the demo works with zero dependencies
beyond FastAPI/uvicorn.
"""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

MAX_QUEUE = 2000


class Bus:
    def __init__(self) -> None:
        self._subs: list[asyncio.Queue] = []
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def broadcast(self, kind: str, payload: dict[str, Any]) -> None:
        """Thread-safe fan-out. Safe to call from worker threads."""
        msg = {"kind": kind, "payload": payload}
        payload_txt = json.dumps(msg, default=str)
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self._push_all, payload_txt)
        except RuntimeError:
            pass

    def _push_all(self, text: str) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(text)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(text)
                except Exception:
                    pass

    @property
    def subscribers(self) -> int:
        return len(self._subs)
