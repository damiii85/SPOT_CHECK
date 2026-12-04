"""Application configuration loaded from the project root."""
from dataclasses import dataclass, field
import os
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    database_path: Path
    store_api_key: str | None = field(default=None, repr=False)
    reb_api_key: str | None = field(default=None, repr=False)
    kakao_rest_api_key: str | None = field(default=None, repr=False)
    gms_api_key: str | None = field(default=None, repr=False)
    gms_base_url: str | None = None
    gms_model: str | None = None
    kakao_map_js_key: str | None = field(default=None, repr=False)
    tago_api_key: str | None = field(default=None, repr=False)


def load_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    database_path = Path(os.getenv("SPOT_CHECK_DB_PATH") or ".local/spot_check.sqlite3")
    return Settings(
        database_path=PROJECT_ROOT / database_path,
        store_api_key=os.getenv("STORE_API_KEY"),
        reb_api_key=os.getenv("REB_API_KEY"),
        kakao_rest_api_key=os.getenv("KAKAO_REST_API_KEY"),
        gms_api_key=os.getenv("GMS_API_KEY"),
        gms_base_url=os.getenv("GMS_BASE_URL"),
        gms_model=os.getenv("GMS_MODEL"),
        kakao_map_js_key=(os.getenv("KAKAO_MAP_JS_KEY") or "").strip() or None,
        tago_api_key=(os.getenv("TAGO_API_KEY") or "").strip() or None,
    )
