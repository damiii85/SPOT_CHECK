"""Look up nearby facilities through Kakao Local category search."""
from typing import Literal

from pydantic import BaseModel, Field
import requests

from backend.config import Settings
from backend.tools.registry import failure, success


SOURCE = "https://developers.kakao.com/docs/ko/local/dev-guide#search-by-category"
ENDPOINT = "https://dapi.kakao.com/v2/local/search/category.json"
Category = Literal[
    "MT1", "CS2", "PS3", "SC4", "AC5", "PK6", "OL7", "SW8", "BK9",
    "CT1", "AG2", "PO3", "AT4", "AD5", "FD6", "CE7", "HP8", "PM9",
]


class NearbyQuery(BaseModel, extra="forbid"):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    category: Category
    radius_m: int = Field(ge=1, le=20000)


class _Place(BaseModel):
    id: str = Field(min_length=1)
    place_name: str = Field(min_length=1)
    address_name: str
    road_address_name: str
    x: float = Field(ge=-180, le=180)
    y: float = Field(ge=-90, le=90)
    place_url: str
    distance: int = Field(ge=0)


class _SearchMetadata(BaseModel):
    total_count: int = Field(ge=0)
    is_end: bool


class _SearchResponse(BaseModel):
    meta: _SearchMetadata
    documents: list[_Place]


def search_nearby(query: NearbyQuery, settings: Settings) -> dict:
    if not settings.kakao_rest_api_key:
        return failure(SOURCE, "MISSING_API_KEY", "The Kakao Local API key is missing.")
    try:
        response = requests.get(
            ENDPOINT,
            headers={"Authorization": f"KakaoAK {settings.kakao_rest_api_key}"},
            params={
                "x": query.lng, "y": query.lat, "category_group_code": query.category,
                "radius": query.radius_m, "sort": "distance", "page": 1, "size": 15,
            },
            timeout=(3, 10),
            allow_redirects=False,
        )
        if response.status_code == 429:
            return failure(SOURCE, "RATE_LIMITED", "The Kakao Local API call limit was reached.")
        if response.status_code != 200:
            return failure(SOURCE, "UPSTREAM_ERROR", "The Kakao Local API returned an HTTP error.")
        payload = _SearchResponse.model_validate(response.json())
        if bool(payload.documents) != (payload.meta.total_count > 0):
            raise ValueError("Inconsistent place results")
    except requests.Timeout:
        return failure(SOURCE, "TIMEOUT", "The Kakao Local API did not respond in time.")
    except requests.RequestException:
        return failure(SOURCE, "UPSTREAM_ERROR", "The Kakao Local API request failed.")
    except ValueError:
        return failure(SOURCE, "UPSTREAM_ERROR", "The Kakao Local API returned unexpected data.")

    return success(SOURCE, {
        "category": query.category,
        "radius_m": query.radius_m,
        "total_count": payload.meta.total_count,
        "has_more": not payload.meta.is_end,
        "places": [
            {
                "place_id": place.id,
                "name": place.place_name,
                "address": place.road_address_name or place.address_name,
                "lat": place.y,
                "lng": place.x,
                "url": place.place_url,
                "distance_m": place.distance,
            }
            for place in payload.documents
        ],
    })
