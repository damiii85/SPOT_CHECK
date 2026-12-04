"""Read small-retail rent and vacancy statistics from R-ONE."""
from datetime import date
from math import isfinite

from pydantic import BaseModel, Field
import requests

from backend.config import Settings
from backend.tools.registry import failure, success


SOURCE = "https://www.reb.or.kr/r-one/portal/openapi/openApiDevPage.do"
TABLE_API = "SttsApiTblData"
ENDPOINT = f"https://www.reb.or.kr/r-one/openapi/{TABLE_API}.do"
SERIES = {
    "rent": ("T248223134698125", "T269273143698159"),
    "vacancy_rate": ("T241833134686576", "T262053143683833"),
}
# Administrative province prefix -> R-ONE classification ID for these tables.
PROVINCES = {
    "11": 500002, "26": 500003, "27": 500004, "28": 500005,
    "29": 500006, "30": 500007, "31": 500008, "36": 500009,
    "41": 500010, "42": 500011, "51": 500011, "43": 500012,
    "44": 500013, "45": 500014, "52": 500014, "46": 500015,
    "47": 500016, "48": 500017, "50": 500018,
}
TABLE_CHANGE = "202603"
LAND_PRICE_TABLE = "A_2024_00903"


class MarketStatsQuery(BaseModel, extra="forbid"):
    region_code: str = Field(pattern=r"^(?:[0-9]{2}|[0-9]{5}|[0-9]{8}|[0-9]{10})$")
    reference_date: date | None = None
    include_land_price: bool = False


class ProviderError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _read_series(api_key: str, table: str, classification: int, start_year: int, cycle: str = "QY") -> list:
    response = requests.get(
        ENDPOINT,
        params={
            "KEY": api_key, "Type": "json", "pIndex": 1, "pSize": 100,
            "STATBL_ID": table, "DTACYCLE_CD": cycle, "CLS_ID": classification,
            "ITM_ID": 100001, "START_WRTTIME": str(start_year),
        },
        timeout=(3, 10),
        allow_redirects=False,
    )
    if response.status_code == 429:
        raise ProviderError("RATE_LIMITED", "The R-ONE API call limit was reached.")
    if response.status_code != 200:
        raise ProviderError("UPSTREAM_ERROR", "The R-ONE API returned an HTTP error.")
    payload = response.json()
    if "RESULT" in payload:
        if payload["RESULT"]["CODE"] == "INFO-200":
            return []
        raise ProviderError("UPSTREAM_ERROR", "The R-ONE API did not report success.")

    header, data = payload[TABLE_API]
    count, result = header["head"]
    rows = data["row"]
    if result["RESULT"]["CODE"] != "INFO-000" or not isinstance(rows, list):
        raise ValueError("Invalid R-ONE result")
    if int(count["list_total_count"]) != len(rows):
        raise ValueError("Incomplete R-ONE series")
    for row in rows:
        period = row["WRTTIME_IDTFR_ID"]
        if (row["STATBL_ID"] != table or int(row["CLS_ID"]) != classification
                or int(row["ITM_ID"]) != 100001 or len(period) != 6
                or not period.isdigit() or not 1 <= int(period[4:]) <= (12 if cycle == "MM" else 4)):
            raise ValueError("Unexpected R-ONE row")
    return rows


def _metric(metric: str, rows: list, table: str, prefix: str, cutoff: str | None) -> dict:
    rows = [row for row in rows if cutoff is None or row["WRTTIME_IDTFR_ID"] <= cutoff]
    row = max(rows, key=lambda item: item["WRTTIME_IDTFR_ID"]) if rows else {}
    value = row.get("DTA_VAL")
    if value is not None:
        value = float(value)
        if not isfinite(value):
            raise ValueError("Invalid R-ONE value")
    return {
        "metric": metric, "value": value, "unit": row.get("UI_NM"),
        "region_code": prefix, "region_name": row.get("CLS_NM"),
        "region_scope": "province", "period": row.get("WRTTIME_IDTFR_ID"),
        "period_label": row.get("WRTTIME_DESC"), "table_id": table,
    }


def get_market_stats(query: MarketStatsQuery, settings: Settings) -> dict:
    if not settings.reb_api_key:
        return failure(SOURCE, "MISSING_API_KEY", "The R-ONE API key is missing.")
    prefix = query.region_code[:2]
    classification = PROVINCES.get(prefix)
    if classification is None:
        return failure(SOURCE, "INVALID_INPUT", "Unknown administrative province code.")

    reference = query.reference_date
    cutoff = f"{reference.year:04d}{(reference.month - 1) // 3 + 1:02d}" if reference else None
    use_current = cutoff is None or cutoff >= TABLE_CHANGE
    start_year = 2026 if use_current else max(2024, reference.year - 1)
    metrics = []
    try:
        for name, (previous, current) in SERIES.items():
            table = current if use_current else previous
            rows = [] if cutoff and cutoff < "202403" else _read_series(
                settings.reb_api_key, table, classification, start_year,
            )
            metrics.append(_metric(name, rows, table, prefix, cutoff))
    except requests.Timeout:
        return failure(SOURCE, "TIMEOUT", "The R-ONE API did not respond in time.")
    except requests.RequestException:
        return failure(SOURCE, "UPSTREAM_ERROR", "The R-ONE API request failed.")
    except ProviderError as error:
        return failure(SOURCE, error.code, str(error))
    except (KeyError, TypeError, ValueError):
        return failure(SOURCE, "UPSTREAM_ERROR", "The R-ONE API returned unexpected data.")

    land_price = None
    if query.include_land_price:
        month = reference.strftime("%Y%m") if reference else None
        try:
            rows = _read_series(settings.reb_api_key, LAND_PRICE_TABLE, 500001, 2024, "MM")
            land_price = _metric("land_price_change", rows, LAND_PRICE_TABLE, "national", month)
            land_price["region_scope"] = "national"
        except (requests.RequestException, KeyError, TypeError, ValueError):
            pass  # This independent reference must not hide available rent and vacancy figures.

    return success(SOURCE, {
        "requested_region_code": query.region_code,
        "reference_date": reference.isoformat() if reference else None,
        "property_type": "small_retail",
        "metrics": metrics,
        "land_price_change": land_price,
    })
