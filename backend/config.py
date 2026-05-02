from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DOTENV_PATH = ROOT_DIR / ".env.local"


class ConfigError(RuntimeError):
    """Raised when required local configuration is missing."""


@dataclass(frozen=True)
class AppConfig:
    text_provider: str
    openai_api_key: str | None
    openai_text_model: str
    gemini_api_key: str | None
    gemini_text_model: str
    gemini_image_model: str
    wb_api_token: str | None
    kaspi_api_token: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_ids: tuple[int, ...] = ()
    kaspi_pricing_telegram_enabled: bool = False


def load_env_file(path: Path = DOTENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def load_config() -> AppConfig:
    file_values = load_env_file()

    def resolve(key: str, default: str | None = None) -> str | None:
        return os.environ.get(key) or file_values.get(key) or default

    return AppConfig(
        text_provider=(resolve("TEXT_PROVIDER", "gemini") or "gemini").strip().lower(),
        openai_api_key=resolve("OPENAI_API_KEY"),
        openai_text_model=resolve("OPENAI_TEXT_MODEL", "gpt-5.4") or "gpt-5.4",
        gemini_api_key=resolve("GEMINI_API_KEY"),
        gemini_text_model=resolve("GEMINI_TEXT_MODEL", "gemini-2.5-flash") or "gemini-2.5-flash",
        gemini_image_model=resolve(
            "GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image-preview"
        )
        or "gemini-3.1-flash-image-preview",
        wb_api_token=resolve("WB_API_TOKEN"),
        kaspi_api_token=resolve("KASPI_API_TOKEN"),
        telegram_bot_token=resolve("TELEGRAM_BOT_TOKEN"),
        telegram_chat_ids=parse_chat_ids(resolve("TELEGRAM_CHAT_IDS")),
        kaspi_pricing_telegram_enabled=parse_bool(
            resolve("KASPI_PRICING_TELEGRAM_ENABLED")
        ),
    )


def ensure_key(value: str | None, label: str) -> str:
    if value:
        return value
    raise ConfigError(f"Не найден ключ {label}. Добавьте его в .env.local.")


def parse_chat_ids(raw_value: str | None) -> tuple[int, ...]:
    if not raw_value:
        return ()

    result: list[int] = []
    for chunk in raw_value.split(","):
        candidate = chunk.strip()
        if not candidate:
            continue
        try:
            result.append(int(candidate))
        except ValueError as exc:
            raise ConfigError(
                "TELEGRAM_CHAT_IDS должен содержать список числовых chat_id через запятую."
            ) from exc
    return tuple(result)


def parse_bool(raw_value: str | None) -> bool:
    if raw_value is None:
        return False
    return raw_value.strip().lower() in {"1", "true", "yes", "on", "y", "да"}
