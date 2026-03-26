from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import tomllib


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw is not None else default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw is not None else default


@dataclass(slots=True)
class Settings:
    project_name: str
    data_dir: Path
    runtime_db: Path
    gamma_url: str
    data_api_url: str
    clob_url: str
    request_timeout_seconds: float
    event_page_size: int
    forecast_hours_fresh: int
    observation_hours_fresh: int
    supported_source_families: tuple[str, ...]
    preferred_models: tuple[str, ...]
    paper_bankroll: float
    min_net_edge: float
    kelly_fraction: float
    max_event_exposure: float
    max_station_exposure: float
    max_total_exposure: float
    daily_loss_cap: float
    max_open_orders: int
    slippage_bps_default: int
    confidence_haircut_floor: float
    min_resolved_event_days: int
    paper_days_required: int
    base_slippage_bps: int
    stress_slippage_bps: int
    min_train_samples_for_calibration: int
    live_enabled: bool
    allow_live: bool

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def runtime_dir(self) -> Path:
        return self.runtime_db.parent


def load_settings(config_path: str | None = None) -> Settings:
    resolved_config_path = Path(
        config_path
        or os.getenv("WEATHER_POLY_EDGE_CONFIG")
        or "configs/default.toml"
    )
    with resolved_config_path.open("rb") as fh:
        raw = tomllib.load(fh)

    storage = raw["storage"]
    polymarket = raw["polymarket"]
    weather = raw["weather"]
    risk = raw["risk"]
    evaluation = raw["evaluation"]

    data_dir = Path(os.getenv("WEATHER_POLY_EDGE_DATA_DIR", storage["data_dir"]))
    runtime_db = Path(
        os.getenv("WEATHER_POLY_EDGE_RUNTIME_DB", storage["runtime_db"])
    )

    settings = Settings(
        project_name=raw["project"]["name"],
        data_dir=data_dir,
        runtime_db=runtime_db,
        gamma_url=os.getenv("WEATHER_POLY_EDGE_GAMMA_URL", polymarket["gamma_url"]),
        data_api_url=os.getenv(
            "WEATHER_POLY_EDGE_DATA_API_URL", polymarket["data_api_url"]
        ),
        clob_url=os.getenv("WEATHER_POLY_EDGE_POLYMARKET_HOST", polymarket["clob_url"]),
        request_timeout_seconds=_env_float(
            "WEATHER_POLY_EDGE_REQUEST_TIMEOUT_SECONDS",
            polymarket["request_timeout_seconds"],
        ),
        event_page_size=_env_int(
            "WEATHER_POLY_EDGE_EVENT_PAGE_SIZE", polymarket["event_page_size"]
        ),
        forecast_hours_fresh=_env_int(
            "WEATHER_POLY_EDGE_FORECAST_HOURS_FRESH", weather["forecast_hours_fresh"]
        ),
        observation_hours_fresh=_env_int(
            "WEATHER_POLY_EDGE_OBSERVATION_HOURS_FRESH",
            weather["observation_hours_fresh"],
        ),
        supported_source_families=tuple(weather["supported_source_families"]),
        preferred_models=tuple(weather["preferred_models"]),
        paper_bankroll=_env_float(
            "WEATHER_POLY_EDGE_PAPER_BANKROLL", risk["paper_bankroll"]
        ),
        min_net_edge=_env_float(
            "WEATHER_POLY_EDGE_MIN_NET_EDGE", risk["min_net_edge"]
        ),
        kelly_fraction=_env_float(
            "WEATHER_POLY_EDGE_KELLY_FRACTION", risk["kelly_fraction"]
        ),
        max_event_exposure=_env_float(
            "WEATHER_POLY_EDGE_MAX_EVENT_EXPOSURE", risk["max_event_exposure"]
        ),
        max_station_exposure=_env_float(
            "WEATHER_POLY_EDGE_MAX_STATION_EXPOSURE", risk["max_station_exposure"]
        ),
        max_total_exposure=_env_float(
            "WEATHER_POLY_EDGE_MAX_TOTAL_EXPOSURE", risk["max_total_exposure"]
        ),
        daily_loss_cap=_env_float(
            "WEATHER_POLY_EDGE_DAILY_LOSS_CAP", risk["daily_loss_cap"]
        ),
        max_open_orders=_env_int(
            "WEATHER_POLY_EDGE_MAX_OPEN_ORDERS", risk["max_open_orders"]
        ),
        slippage_bps_default=_env_int(
            "WEATHER_POLY_EDGE_SLIPPAGE_BPS_DEFAULT",
            risk["slippage_bps_default"],
        ),
        confidence_haircut_floor=_env_float(
            "WEATHER_POLY_EDGE_CONFIDENCE_HAIRCUT_FLOOR",
            risk["confidence_haircut_floor"],
        ),
        min_resolved_event_days=_env_int(
            "WEATHER_POLY_EDGE_MIN_RESOLVED_EVENT_DAYS",
            evaluation["min_resolved_event_days"],
        ),
        paper_days_required=_env_int(
            "WEATHER_POLY_EDGE_PAPER_DAYS_REQUIRED",
            evaluation["paper_days_required"],
        ),
        base_slippage_bps=_env_int(
            "WEATHER_POLY_EDGE_BASE_SLIPPAGE_BPS",
            evaluation["base_slippage_bps"],
        ),
        stress_slippage_bps=_env_int(
            "WEATHER_POLY_EDGE_STRESS_SLIPPAGE_BPS",
            evaluation["stress_slippage_bps"],
        ),
        min_train_samples_for_calibration=_env_int(
            "WEATHER_POLY_EDGE_MIN_TRAIN_SAMPLES_FOR_CALIBRATION",
            evaluation["min_train_samples_for_calibration"],
        ),
        live_enabled=_env_bool("WEATHER_POLY_EDGE_LIVE_ENABLED", False),
        allow_live=_env_bool("WEATHER_POLY_EDGE_ALLOW_LIVE", False),
    )

    for path in (
        settings.data_dir,
        settings.raw_dir,
        settings.processed_dir,
        settings.reports_dir,
        settings.runtime_dir,
    ):
        path.mkdir(parents=True, exist_ok=True)

    return settings


SETTINGS = load_settings()

