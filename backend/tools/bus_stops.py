"""Count bus stops within TAGO's 500 m coordinate search radius."""
from urllib.parse import unquote

from pydantic import BaseModel, Field
import requests

from backend.config import Settings
from backend.tools.registry import failure, success


SOURCE = "https://www.data.go.kr/data/15096280/standard.do"
ENDPOINT = "https://apis.data.go.kr/1613000/BusSttnInfoInqireService/getCrdntPrxmtSttnList"
RADIUS_M = 500


class BusStopQuery(BaseModel, extra="forbid"):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


def count_bus_stops(query: BusStopQuery, settings: Settings) -> dict:
    if not settings.tago_api_key:
        return failure(SOURCE, "MISSING_API_KEY", "The TAGO API key is missing.")
    try:
        response = requests.get(
            ENDPOINT, params={
                "serviceKey": unquote(settings.tago_api_key), "gpsLati": query.lat, "gpsLong": query.lng,
                "pageNo": 1, "numOfRows": 1, "_type": "json",
            },
            timeout=(3, 8), allow_redirects=False,
        )
        if response.status_code == 429:
            return failure(SOURCE, "RATE_LIMITED", "The TAGO API call limit was reached.")
        if response.status_code != 200:
            raise ValueError("TAGO HTTP error")
        data = response.json()["response"]
        code = str(data["header"]["resultCode"]).zfill(2)
        if code != "00":
            raise ValueError("TAGO result error")
        total = int(data["body"]["totalCount"])
        if total < 0:
            raise ValueError("Invalid stop count")
    except requests.Timeout:
        return failure(SOURCE, "TIMEOUT", "The TAGO API did not respond in time.")
    except (requests.RequestException, KeyError, TypeError, ValueError):
        return failure(SOURCE, "UPSTREAM_ERROR", "The TAGO bus stop count could not be verified.")
    return success(SOURCE, {"count": total, "radius_m": RADIUS_M})
