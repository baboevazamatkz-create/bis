"""Проверка подключения моделей: отвечает ли каждый провайдер, умеет ли JSON, сколько думает."""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

from bis.llm.extract import parse_json
from bis.llm.gateway import LLMGateway
from bis.llm.types import LLMError, Message, ModelAdmissionError

HINTS = [
    ("PermissionDenied", "Нет прав на модель: выдайте сервисному аккаунту ключа роль ai.languageModels.user в каталоге"),
    ("Permission denied", "Нет прав: выдайте сервисному аккаунту роль ai.languageModels.user в каталоге"),
    ("not found or invalid", "Ключ не принят: проверьте, что сохранён секретный ключ целиком (для AI Studio — строка AQVN…)"),
    ("Failed to authenticate", "Ключ не принят: проверьте секретный ключ"),
    ("Failed to parse model URI", "Неверный адрес модели: gpt://<каталог>/<модель>/latest, проверьте YANDEX_FOLDER_ID"),
    ("does not match with service account folder", "Каталог в адресе модели не совпадает с каталогом сервисного аккаунта ключа"),
    ('"Forbidden"', "Модель закрыта для ключа: откройте её в AI Studio (галерея моделей) и проверьте платёжный аккаунт"),
    ("Failed to get model", "Такой модели в AI Studio нет — проверьте название"),
    ("local-vision: сеть", "Локальная модель зрения не запущена: установите Ollama и выполните ollama pull llama3.2-vision "
                           "(deploy/install-vision-windows.ps1)"),
    ("сеть", "Нет связи с сервисом: проверьте сеть и адрес base_url"),
]


def hint_for(error: str) -> str | None:
    return next((h for key, h in HINTS if key in error), None)


def check_providers(gateway: LLMGateway, *, task: str | None = None, json_check: bool = True) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    active = set(gateway.routes.get(task) or gateway.routes.get('default') or gateway.entries) if task else (
        {name for names in gateway.routes.values() for name in names} if gateway.routes else set(gateway.entries))
    for name, entry in gateway.entries.items():
        if name not in active:
            continue
        model = getattr(entry.provider, "model", "")
        if model in ("offline", ""):
            continue
        routes = [task for task, names in gateway.routes.items() if name in names]
        started = time.monotonic()
        try:
            r = gateway._call(entry.provider, [Message(role="user", content="Ответь одним словом: столица России?")], None, 16, False, False, retired=gateway._retired)
            seconds = round(time.monotonic() - started, 1)
            json_ok = None
            if json_check:
                try:
                    j = gateway._call(entry.provider, [Message(role="system", content="Отвечай только JSON."),
                                                 Message(role="user", content='Верни {"ok": true}')],
                                                tools=None, max_tokens=30, json_mode=True, mask=False, retired=gateway._retired)
                    json_ok = parse_json(j.message.content) is not None
                except ModelAdmissionError:
                    json_ok = None
                except LLMError:
                    json_ok = False
            out.append({"provider": name, "model": model, "ok": True, "reply": r.message.content.strip()[:80],
                        "json": json_ok, "seconds": seconds, "routes": routes,
                        "capabilities": list(entry.capabilities)})
        except ModelAdmissionError as e:
            out.append({"provider": name, "model": model, "ok": False, "skipped": e.reason, "error": str(e),
                        "routes": routes, "capabilities": list(entry.capabilities)})
            break
        except LLMError as e:
            out.append({"provider": name, "model": model, "ok": False, "error": str(e)[:400], "hint": hint_for(str(e)),
                        "routes": routes, "capabilities": list(entry.capabilities)})
    for result in out:
        if result.get("skipped"):
            continue
        gateway.health[result['provider']] = {
            'provider': result['provider'], 'ok': result['ok'],
            'error': result.get('error'), 'checked_at': dt.datetime.now(dt.UTC).isoformat()}
    return out
