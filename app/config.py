"""全局配置：读取 .env、解析测试基准日、统一路径。"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)


def _resolve(path_str: str) -> Path:
    p = Path(path_str)
    return p if p.is_absolute() else (ROOT / p)


class Settings:
    """配置单例。每次读取环境变量，便于测试时用 monkeypatch 覆盖。"""

    @property
    def api_key(self) -> str:
        return os.getenv("DEEPSEEK_API_KEY", "").strip()

    @property
    def base_url(self) -> str:
        return os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1").strip()

    @property
    def model(self) -> str:
        return os.getenv("STUDYAGENT_MODEL", "deepseek-chat").strip()

    @property
    def db_path(self) -> Path:
        return _resolve(os.getenv("STUDYAGENT_DB", "data/study.db"))

    @property
    def today(self) -> date:
        """测试基准日。附录 C.1 规定为 2026-11-06；未设置则取系统当天。"""
        raw = os.getenv("STUDYAGENT_TODAY", "").strip()
        if raw:
            return date.fromisoformat(raw)
        return date.today()

    @property
    def faults(self) -> dict[str, str]:
        """故障注入。格式 STUDYAGENT_FAULT="get_assignments=timeout;create_task=error"。"""
        raw = os.getenv("STUDYAGENT_FAULT", "").strip()
        out: dict[str, str] = {}
        if not raw:
            return out
        for item in raw.split(";"):
            item = item.strip()
            if not item or "=" not in item:
                continue
            name, kind = item.split("=", 1)
            out[name.strip()] = kind.strip()
        return out


settings = Settings()


def today() -> date:
    return settings.today


def next_week_range(base: date | None = None) -> tuple[date, date]:
    """返回基准日所在周之后的一周（周一至周日）。2026-11-06(周五) → 11-09~11-15。"""
    base = base or today()
    next_monday = base + timedelta(days=(7 - base.weekday()))
    return next_monday, next_monday + timedelta(days=6)


def now_stamp() -> str:
    """写入数据库的创建/更新时间戳。使用基准日的日期部分 + 真实时钟，保证可复现。"""
    real = datetime.now().strftime("%H:%M:%S")
    return f"{today().isoformat()} {real}"
