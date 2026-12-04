"""Tool registration and shared result format."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ValidationError

from backend.config import Settings


def _metadata(source: str) -> dict[str, str]:
    return {"source": source, "fetched_at": datetime.now(timezone.utc).isoformat()}


def success(source: str, data: dict) -> dict:
    return {"ok": True, "data": data, **_metadata(source)}


def failure(source: str, code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}, **_metadata(source)}


@dataclass(frozen=True)
class Tool:
    description: str
    source: str
    input_model: type[BaseModel]
    execute: Callable[[Any, Settings], dict]

    def invoke(self, arguments: Mapping, settings: Settings) -> dict:
        try:
            parsed = self.input_model.model_validate(arguments)
        except ValidationError:
            return failure(self.source, "INVALID_INPUT", "Check the tool arguments.")
        return self.execute(parsed, settings)


def build_registry() -> dict[str, Tool]:
    from backend.tools.bus_stops import SOURCE as TAGO_SOURCE, BusStopQuery, count_bus_stops
    from backend.tools.candidates import SOURCE as STORE_SOURCE, CandidateQuery, search_candidates
    from backend.tools.market_stats import SOURCE as REB_SOURCE, MarketStatsQuery, get_market_stats
    from backend.tools.nearby import SOURCE as KAKAO_SOURCE, NearbyQuery, search_nearby

    return {
        "search_candidates": Tool(
            description="Use to find candidate neighborhoods by administrative region and industry code.",
            source=STORE_SOURCE,
            input_model=CandidateQuery,
            execute=search_candidates,
        ),
        "get_market_stats": Tool(
            description="Use to retrieve province-level small-retail rent and vacancy statistics.",
            source=REB_SOURCE,
            input_model=MarketStatsQuery,
            execute=get_market_stats,
        ),
        "search_nearby": Tool(
            description="Use to find nearby stations or facilities by candidate coordinates and category code.",
            source=KAKAO_SOURCE,
            input_model=NearbyQuery,
            execute=search_nearby,
        ),
        "count_bus_stops": Tool(
            description="Count bus stops within 500 m of candidate coordinates.",
            source=TAGO_SOURCE,
            input_model=BusStopQuery,
            execute=count_bus_stops,
        ),
    }
