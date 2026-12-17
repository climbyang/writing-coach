"""Runtime configuration: secrets from .env, household settings from config/settings.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[3]


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMSettings:
    base_url: str = "https://api.deepseek.com"
    assess_model: str = "deepseek-flash"
    coach_model: str = "deepseek-flash"
    daily_cap: int = 200
    assess_samples: int = 3  # independent markings per essay; the median is kept
    scan_samples: int = 5    # independent error scans; an error needs most of them
    assess_timeout_s: float = 180.0
    coach_timeout_s: float = 30.0


@dataclass(frozen=True)
class Settings:
    timezone: str = "UTC"
    host: str = "0.0.0.0"
    port: int = 8780
    # Address the tablet uses to reach this server, for pairing links.
    server_url: str = "http://127.0.0.1:8780"
    data_dir: Path = REPO_ROOT / "data"
    web_dir: Path = REPO_ROOT / "web" / "dist"
    topics_file: Path = REPO_ROOT / "server" / "topics" / "topics.yaml"
    ipad_ips: frozenset[str] = frozenset()
    telegram_chat_ids: frozenset[int] = frozenset()
    telegram_token: str = ""
    llm_api_key: str = ""
    # Real names (child, family, school) -> placeholder, applied before any LLM call.
    redact_names: dict[str, str] = field(default_factory=dict)
    year_target: int = 5
    report_time: str = "20:30"
    backup_keep_days: int = 30
    llm: LLMSettings = LLMSettings()
    # Defaults for parent-adjustable values; the live values are kept in the database.
    default_quota: dict[str, int] = field(
        default_factory=lambda: {"narrative": 1, "information": 1, "persuasive": 2})
    default_timer_min: int = 42
    default_daily_max: int = 1

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load(root: Path = REPO_ROOT) -> Settings:
    load_dotenv(root / ".env")
    path = root / "config" / "settings.yaml"
    raw: dict = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        llm_raw = raw.get("llm") or {}
        llm = LLMSettings(**{k: v for k, v in llm_raw.items()
                             if k in LLMSettings.__dataclass_fields__})
        s = Settings(
            timezone=str(raw.get("timezone", "UTC")),
            host=str(raw.get("host", "0.0.0.0")),
            port=int(raw.get("port", 8780)),
            server_url=str(raw.get("server_url", f"http://127.0.0.1:{raw.get('port', 8780)}")),
            data_dir=root / str(raw.get("data_dir", "data")),
            web_dir=root / "web" / "dist",
            topics_file=root / "server" / "topics" / "topics.yaml",
            ipad_ips=frozenset(str(ip) for ip in raw.get("ipad_ips") or []),
            telegram_chat_ids=frozenset(int(c) for c in raw.get("telegram_chat_ids") or []),
            telegram_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            llm_api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
            redact_names={str(k): str(v) for k, v in (raw.get("redact_names") or {}).items()},
            year_target=int(raw.get("year_target", 5)),
            report_time=str(raw.get("report_time", "20:30")),
            backup_keep_days=int(raw.get("backup_keep_days", 30)),
            llm=llm,
            default_quota={str(k): int(v) for k, v in
                           (raw.get("default_quota") or Settings().default_quota).items()},
            default_timer_min=int(raw.get("default_timer_min", 42)),
            default_daily_max=int(raw.get("default_daily_max", 1)),
        )
        s.tz  # validate the zone name early
    except (TypeError, ValueError, KeyError) as exc:
        raise ConfigError(f"invalid config/settings.yaml: {exc}") from exc
    except Exception as exc:  # ZoneInfoNotFoundError and friends
        raise ConfigError(f"invalid config: {exc}") from exc
    return s
