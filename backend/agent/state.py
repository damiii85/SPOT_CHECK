"""Input schema and graph state for a recommendation request."""
from datetime import date
from typing import Literal, TypedDict

from pydantic import BaseModel, Field, field_validator

from backend.tools.nearby import Category
from backend.agent.resolution import PlaceAnchor


class RequestIntent(BaseModel):
    intent: Literal["recommend", "help"]
    analysis_basis: Literal["location_search", "condition_update", "usage_question"] | None = Field(default=None, exclude=True)
    region: str | None = Field(default=None, max_length=100)
    landmark: str | None = Field(default=None, max_length=100)
    industry: str | None = Field(default=None, max_length=100)
    max_landmark_distance_m: int | None = Field(default=None, gt=0, le=20000)
    max_station_distance_m: int | None = Field(default=None, gt=0, le=20000)
    max_monthly_rent_krw: int | None = Field(default=None, gt=0)
    reference_date: date | None = None
    visit_date: date | None = None
    prefer_fewer_competitors: bool | None = None


    allow_adjacent: bool | None = None
    alternate_regions: list[str] | None = Field(default=None, max_length=10)
    max_candidates: int | None = Field(default=None, ge=1, le=50)
    facility_categories: list[Category] | None = Field(default=None, max_length=3)
    clear_conditions: list[Literal["landmark", "max_landmark_distance_m", "max_station_distance_m", "max_monthly_rent_krw",
                                   "allow_adjacent", "alternate_regions", "max_candidates",
                                   "facility_categories", "reference_date", "visit_date",
                                   "prefer_fewer_competitors"]] = Field(default_factory=list)

    @field_validator("clear_conditions", mode="before")
    @classmethod
    def empty_clear_conditions(cls, value):
        return [] if value is None else value


class RentInput(BaseModel, extra="forbid"):
    candidate_id: str = Field(min_length=1, max_length=80)
    listing_reference: str = Field(min_length=1, max_length=200)
    monthly_rent_krw: int = Field(ge=0)
    checked_on: date


class AgentState(TypedDict, total=False):
    place_anchor: PlaceAnchor | None
    message: str
    previous_intent: RequestIntent
    previous_industry: dict[str, str]
    rent_inputs: list[RentInput]
    replan: list[dict]
    intent: RequestIntent
    region_code: str
    industry_code: str
    industry_name: str
    plan: dict[str, dict]
    lookup_results: list[dict]
    warnings: list[str]
    status: Literal["completed", "needs_input", "partial"]
    reply: str
    top_candidate_id: str | None
