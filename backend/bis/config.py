"""Настройки платформы. Все параметры задаются переменными окружения с префиксом BIS_."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Sensitivity = Literal["public", "internal", "confidential"]
PILOT_BIND = "127.0.0.1"
DEFAULT_SECRET_KEY = "change-me-in-production"
KNOWN_INSECURE_JWT_KEYS = frozenset({
    DEFAULT_SECRET_KEY,
    "synthetic-signing-key-for-startup-tests",
})


class ProviderConfig(BaseModel):
    """Описание LLM-провайдера.

    kind:
      - openai_compat — vLLM, Ollama, YandexGPT (AI Studio), любые OpenAI-совместимые API;
      - gigachat      — GigaChat (Сбер);
      - anthropic     — Claude (там, где доступен легально);
      - offline       — без модели: извлекающие ответы по найденным фрагментам (демо/резерв);
      - scripted      — для тестов.
    max_sensitivity — максимальный уровень данных, которые можно отправлять провайдеру:
      public (нормативы) < internal (данные организации) < confidential (ПДн, коммерческая тайна).
    """

    name: str
    kind: Literal["openai_compat", "gigachat", "anthropic", "offline", "scripted"]
    model: str = ""
    base_url: str | None = None
    api_key: str | None = None
    api_key_env: str | None = None
    auth_scheme: str = "Bearer"
    max_sensitivity: Sensitivity = "internal"
    mask_pii: bool = False
    # Возможности модели: text, tools, vision (понимает изображения: фото, сканы, чертежи)
    capabilities: list[str] = Field(default_factory=lambda: ["text", "tools"])
    timeout: float = 120.0
    temperature: float | None = 0.2
    effort: str | None = None
    verify_ssl: bool | str = True
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("model", "base_url", mode="before")
    @classmethod
    def _expand_env(cls, v: Any) -> Any:
        """${YANDEX_FOLDER_ID} и подобные — из переменных окружения сервера (идентификаторы, не секреты)."""
        import os
        import re

        if not isinstance(v, str):
            return v
        v = re.sub(r"\$\{(\w+):-([^}]*)\}", lambda m: os.environ.get(m.group(1)) or m.group(2), v)  # ${VAR:-по умолчанию}
        return os.path.expandvars(v)

    def resolved_api_key(self) -> str | None:
        import os

        if self.api_key:
            return self.api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env)
        return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BIS_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    database_pool_timeout: float = Field(3, gt=0, le=30)
    database_lock_timeout_ms: int = Field(5000, ge=100, le=60000)
    database_statement_timeout_ms: int = Field(20000, ge=100, le=300000)
    model_initialization_wait_seconds: float = Field(5, gt=0, le=15)
    database_url: str = "postgresql+psycopg://bis:bis@localhost:5432/bis"
    secret_key: str = DEFAULT_SECRET_KEY
    access_token_ttl_minutes: int = 60 * 12
    storage_dir: Path = Path("./data/files")
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8080"]

    # Only these server directories may be connected by administrators. Originals are read-only.
    library_roots: list[Path] = []
    library_pdf_font: Path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")

    # Эмбеддинги
    embedding_provider: Literal["hash", "openai_compat", "yandex"] = "hash"  # yandex — смысловые эмбеддинги AI Studio
    embedding_url: str | None = None
    embedding_model: str = "BAAI/bge-m3"
    embedding_api_key: str | None = None
    embedding_dim: int = 1024
    # pgvector: false — без векторного расширения (старые процессоры, встроенная БД): поиск полнотекстовый
    vector_enabled: bool = True
    embedding_query_prefix: str = ""
    embedding_document_prefix: str = ""

    # Реранкер (необязательно): Cohere-совместимый /rerank (infinity, vLLM, Jina)
    rerank_url: str | None = None
    rerank_model: str = "BAAI/bge-reranker-v2-m3"

    # LLM: JSON-список ProviderConfig и маршруты задач -> упорядоченный список провайдеров
    llm_providers_json: str | None = None
    llm_config_file: Path | None = None
    llm_routes_json: str | None = None
    chat_timeout_seconds: float = Field(180, ge=1, le=1800)

    # Telegram-бот: приём фото, голосовых и документов с площадки, уведомления, решения по предложениям ИИ
    # сводка дня руководителям и напоминание прорабам (местное время BIS)
    digest_hour: int = 18
    remind_hour: int = 16
    digest_sunday: bool = False
    # Вход без пароля только для личного пилота, запущенного через bis local.
    auto_login: bool = False
    telegram_bot_token: str | None = None
    telegram_bot_username: str | None = None  # для ссылки привязки t.me/<бот>?start=<код>
    telegram_webhook_secret: str | None = None  # заголовок X-Telegram-Bot-Api-Secret-Token
    telegram_api_base: str = "https://api.telegram.org"  # или локальный Bot API сервер в закрытом контуре
    public_url: str | None = None  # адрес веб-интерфейса — для ссылок в сообщениях

    # Yandex Cloud (SpeechKit, Vision OCR): каталог и переменная с ключом AI Studio
    yandex_folder_id: str | None = None  # BIS_YANDEX_FOLDER_ID или YANDEX_FOLDER_ID
    yandex_api_key_env: str = "YANDEX_API_KEY"
    ocr_provider: Literal["none", "yandex", "anthropic", "openai", "tesseract"] = "none"  # распознавание сканов и фото документов

    # Голос: stt_provider=openai — OpenAI-совместимый сервер в закрытом контуре; yandex — SpeechKit
    stt_provider: Literal["openai", "yandex"] = "openai"
    stt_url: str | None = None  # например http://stt:8000/v1 (faster-whisper / speaches)
    stt_model: str = "Systran/faster-whisper-large-v3"
    stt_language: str = "ru"
    stt_api_key: str | None = None
    stt_yandex_folder_id: str | None = None  # отдельный каталог SpeechKit, если он отличается от OCR
    stt_yandex_api_key: str | None = None
    tts_url: str | None = None
    tts_model: str = "tts-1"
    tts_voice: str = "alloy"
    tts_api_key: str | None = None

    # Локальный запуск: папка собранного веб-интерфейса (API отдаёт его сам) и путь к ffmpeg
    web_dir: Path | None = None
    ffmpeg: str | None = None

    # Конвертация DXF → DWG (путь к ODA File Converter, необязательно)
    oda_converter: str | None = None

    # Плагины: None — все найденные
    enabled_plugins: list[str] | None = None

    def yandex(self) -> tuple[str | None, str | None]:
        """(каталог, ключ) для сервисов Yandex Cloud."""
        import os

        return (self.yandex_folder_id or os.environ.get("YANDEX_FOLDER_ID"),
                os.environ.get(self.yandex_api_key_env))

    def llm_providers(self) -> list[ProviderConfig]:
        raw: list[dict[str, Any]] | None = None
        if self.llm_config_file:
            if not self.llm_config_file.is_file():
                raise ValueError("Файл настройки модели не найден. Восстановите подключение в Базах данных → ИИ и качество чтения.")
            data = json.loads(self.llm_config_file.read_text(encoding="utf-8"))
            raw = data.get("providers")
        elif self.llm_providers_json:
            raw = json.loads(self.llm_providers_json)
        if not raw:
            # Без настроек работаем в офлайн-режиме: поиск и генерация форм доступны, ответы — извлекающие.
            return [ProviderConfig(name="offline", kind="offline", max_sensitivity="confidential")]
        return [ProviderConfig.model_validate(p) for p in raw]

    def llm_routes(self) -> dict[str, list[str]]:
        if self.llm_config_file:
            if not self.llm_config_file.is_file():
                raise ValueError("Файл настройки модели не найден. Восстановите подключение в Базах данных → ИИ и качество чтения.")
            data = json.loads(self.llm_config_file.read_text(encoding="utf-8"))
            if data.get("routes"):
                return data["routes"]
        if self.llm_routes_json:
            return json.loads(self.llm_routes_json)
        return {}


@lru_cache
def get_settings() -> Settings:
    return Settings()


class UnsafeServerConfiguration(RuntimeError):
    """Настройки HTTP-сервера не обеспечивают безопасный запуск."""


def validate_server_settings(local_bind: str | None = None) -> bool:
    settings = get_settings()
    pilot_bind = local_bind == PILOT_BIND
    if settings.auto_login and not pilot_bind:
        raise UnsafeServerConfiguration(
            f"BIS_AUTO_LOGIN разрешён только при запуске bis local на {PILOT_BIND}. "
            "Для сетевого запуска отключите BIS_AUTO_LOGIN."
        )
    # Generic ASGI entry points cannot attest to the socket bind address.
    secret = settings.secret_key.strip()
    if (not pilot_bind or settings.env == "prod") and (
        len(secret) < 32 or secret in KNOWN_INSECURE_JWT_KEYS
    ):
        raise UnsafeServerConfiguration("Задайте собственный случайный BIS_SECRET_KEY длиной не менее 32 символов.")
    return settings.auto_login
