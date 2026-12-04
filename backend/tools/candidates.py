"""Build candidate neighborhoods from the public store listing API."""
from collections import defaultdict
from datetime import date
from urllib.parse import unquote

from pydantic import BaseModel, Field
import requests

from backend.config import Settings
from backend.tools.registry import failure, success


SOURCE = "https://www.data.go.kr/data/15012005/openapi.do"
ENDPOINT = "https://apis.data.go.kr/B553077/api/open/sdsc2/storeListInDong"
REGION_FIELDS = {2: "ctprvnCd", 5: "signguCd", 8: "adongCd", 10: "adongCd"}
INDUSTRY_FIELDS = {2: "indsLclsCd", 4: "indsMclsCd", 6: "indsSclsCd"}
PAGE_SIZE = 300
MAX_RESULTS = 20_000
MAX_PAGES = (MAX_RESULTS + PAGE_SIZE - 1) // PAGE_SIZE


class CandidateQuery(BaseModel, extra="forbid"):
    region_code: str = Field(pattern=r"^(?:[0-9]{2}|[0-9]{5}|[0-9]{8}|[0-9]{10})$")
    industry_code: str = Field(pattern=r"^[A-Z][0-9](?:[A-Z0-9]{2}){0,2}$")
    reference_date: date | None = None
    include_store_points: bool = False


def search_candidates(query: CandidateQuery, settings: Settings) -> dict:
    if not settings.store_api_key:
        return failure(SOURCE, "MISSING_API_KEY", "The store API key is missing.")

    params = {
        "ServiceKey": unquote(settings.store_api_key),
        "divId": REGION_FIELDS[len(query.region_code)],
        "key": query.region_code,
        INDUSTRY_FIELDS[len(query.industry_code)]: query.industry_code,
        "type": "json",
        "numOfRows": PAGE_SIZE,
    }
    stores = {}
    period = None
    total = None
    try:
        for page in range(1, MAX_PAGES + 1):
            response = requests.get(
                ENDPOINT, params={**params, "pageNo": page},
                timeout=(3, 10), allow_redirects=False,
            )
            if response.status_code == 429:
                return failure(SOURCE, "RATE_LIMITED", "The store API call limit was reached.")
            if response.status_code != 200:
                return failure(SOURCE, "UPSTREAM_ERROR", "The store API returned an HTTP error.")

            payload = response.json()
            code = str(payload["header"]["resultCode"]).zfill(2)
            if code == "22":
                return failure(SOURCE, "RATE_LIMITED", "The store API call limit was reached.")
            if code == "03":
                if stores:
                    raise ValueError("Results disappeared during pagination")
                break
            if code != "00":
                return failure(SOURCE, "UPSTREAM_ERROR", "The store API did not report success.")

            body = payload["body"]
            page_total = int(body["totalCount"])
            if total is not None and page_total != total:
                raise ValueError("Inconsistent result count")
            total = page_total
            if total > MAX_RESULTS:
                return failure(SOURCE, "RESULT_LIMIT", "Choose a smaller region or a more specific industry.")
            items = body.get("items", [])
            if not isinstance(items, list) or (not items and len(stores) != total):
                raise ValueError("Missing or invalid store list")
            page_period = body.get("stdrYm")
            if page_period and period and page_period != period:
                raise ValueError("Inconsistent reference periods")
            period = page_period or period
            stores.update((str(item["bizesId"]), item) for item in items)
            if len(stores) == total:
                break
        else:
            return failure(SOURCE, "RESULT_LIMIT", "The store results could not be fully retrieved.")

        groups = defaultdict(list)
        for item in stores.values():
            groups[str(item["adongCd"])].append(item)

        candidates = []
        for code, items in sorted(groups.items()):
            points = [(float(item["lat"]), float(item["lon"])) for item in items]
            if not all(-90 <= lat <= 90 and -180 <= lng <= 180 for lat, lng in points):
                raise ValueError("Invalid store coordinates")
            candidate = {
                "candidate_id": f"adong:{code}",
                "name": items[0]["adongNm"],
                "region_code": code,
                "district_code": str(items[0]["signguCd"]),
                "district_name": " ".join(
                    name for key in ("ctprvnNm", "signguNm")
                    if isinstance(name := items[0].get(key), str) and name.strip()
                ),
                "lat": sum(lat for lat, _ in points) / len(points),
                "lng": sum(lng for _, lng in points) / len(points),
                "competitor_count": len(items),
                "count_scope": "administrative_neighborhood",
                "search_radius_m": None,
            }
            if query.include_store_points:
                candidate["store_points"] = [{"lat": lat, "lng": lng} for lat, lng in points]
            candidates.append(candidate)
    except requests.Timeout:
        return failure(SOURCE, "TIMEOUT", "The store API did not respond in time.")
    except requests.RequestException:
        return failure(SOURCE, "UPSTREAM_ERROR", "The store API request failed.")
    except (KeyError, TypeError, ValueError):
        return failure(SOURCE, "UPSTREAM_ERROR", "The store API returned unexpected data.")

    return success(SOURCE, {
        "candidates": candidates,
        "industry_code": query.industry_code,
        "requested_reference_date": query.reference_date.isoformat() if query.reference_date else None,
        "actual_reference_period": str(period) if period else None,
        "reference_mode": "latest_available",
    })
