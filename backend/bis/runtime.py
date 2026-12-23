"""Bound long-lived work so cloud failures cannot consume the whole API server."""
from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar


class Capacity:
    def __init__(self, limit: int):
        self.limit = limit
        self._lock = threading.Condition()
        self._active = 0
        self._queue: deque[object] = deque()

    def acquire(self, timeout: float = 0, *, cancelled=None) -> bool:
        with self._lock:
            if self._active < self.limit and not self._queue:
                self._active += 1
                return True
            # HTTP, chat workers and model constructors retain immediate admission.
            if timeout <= 0 or len(self._queue) >= 16:
                return False
            ticket = object()
            deadline = time.monotonic() + timeout
            self._queue.append(ticket)
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or (cancelled and cancelled()):
                        return False
                    if self._queue[0] is ticket and self._active < self.limit:
                        self._active += 1
                        return True
                    self._lock.wait(min(remaining, .2) if cancelled else remaining)
            finally:
                self._queue.remove(ticket)
                self._lock.notify_all()

    def release(self) -> None:
        with self._lock:
            if not self._active:
                raise ValueError("Capacity released without acquisition")
            self._active -= 1
            self._lock.notify_all()

    def snapshot(self) -> dict:
        with self._lock:
            return {'active': self._active, 'limit': self.limit, 'waiting': len(self._queue)}


# Desktop pilot: keep DB connections and AnyIO worker threads for navigation/settings.
chat_workers = Capacity(2)
model_requests = Capacity(4)
# Leave room for two concurrent chats, or one chat and a provider check.
background_model_requests = Capacity(2)
INTERACTIVE_WAIT = 5.0
BACKGROUND_WAIT = 120.0
_cancelled = ContextVar("bis_model_cancelled", default=None)
_background = ContextVar("bis_background", default=False)
model_initializers = Capacity(2)
http_operations = Capacity(6)


@contextmanager
def background_work():
    token = _background.set(True)
    try:
        yield
    finally:
        _background.reset(token)


def is_background() -> bool:
    return _background.get()


@contextmanager
def cancel_model_wait_when(callback):
    token = _cancelled.set(callback)
    try:
        yield
    finally:
        _cancelled.reset(token)


@contextmanager
def model_slot(retired=None):
    from bis.llm.types import ModelAdmissionError

    background = is_background()
    deadline = time.monotonic() + (BACKGROUND_WAIT if background else INTERACTIVE_WAIT)
    chat_cancelled = _cancelled.get()

    def cancelled():
        return (retired and retired.is_set()) or (chat_cancelled and chat_cancelled())

    def check():
        if retired and retired.is_set():
            raise ModelAdmissionError('Настройки ИИ изменились. Повторите запрос с новым подключением.', 'changed')
        if chat_cancelled and chat_cancelled():
            raise ModelAdmissionError('Ожидание ответа отменено.', 'cancelled')

    acquired = []
    try:
        check()
        for pool in ([background_model_requests, model_requests] if background else [model_requests]):
            if not pool.acquire(timeout=deadline - time.monotonic(), cancelled=cancelled):
                check()
                if background:
                    raise ModelAdmissionError('Фоновое чтение не дождалось очереди в BIS. Повторите чтение документа.')
                raise ModelAdmissionError('Все места для запросов в BIS заняты. Запрос не отправлен. Повторите позже.')
            acquired.append(pool)
        check()
        yield
    finally:
        for pool in reversed(acquired):
            pool.release()


def model_load() -> dict:
    total = model_requests.snapshot()
    background = background_model_requests.snapshot()
    return {**total, 'background_limit': background['limit'],
            'waiting': total['waiting'] + background['waiting']}


def snapshot() -> dict:
    return {name: capacity.snapshot() for name, capacity in (
        ('chat_workers', chat_workers), ('model_requests', model_requests),
        ('background_model_requests', background_model_requests),
        ('model_initializers', model_initializers), ('http_operations', http_operations))}
