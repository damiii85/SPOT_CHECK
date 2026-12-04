"""Resolve names to codes returned by the official providers."""
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
import re
from urllib.parse import unquote

import requests

from backend.config import Settings
from backend.tools.candidates import ENDPOINT as STORE_ENDPOINT


ADDRESS_ENDPOINT = "https://dapi.kakao.com/v2/local/search/address.json"
KEYWORD_ENDPOINT = "https://dapi.kakao.com/v2/local/search/keyword.json"
COORD_REGION_ENDPOINT = "https://dapi.kakao.com/v2/local/geo/coord2regioncode.json"
PLACE_RADIUS_M = 1000
PLACE_ALIASES = {
    "동성로": ("대구 중구 중앙로역", "중앙로역", "대구", "중구"),
    "대구동성로": ("대구 중구 중앙로역", "중앙로역", "대구", "중구"),
    "홍대": ("서울 마포구 홍대입구역", "홍대입구역", "서울", "마포구"),
    "서울홍대": ("서울 마포구 홍대입구역", "홍대입구역", "서울", "마포구"),
    "성수": ("서울 성동구 성수역", "성수역", "서울", "성동구"),
    "서울성수": ("서울 성동구 성수역", "성수역", "서울", "성동구"),
}
INDUSTRY_ENDPOINT = STORE_ENDPOINT.rsplit("/", 1)[0] + "/smallUpjongList"
INDUSTRY_FIELDS = (
    ("indsLclsNm", "indsLclsCd"), ("indsMclsNm", "indsMclsCd"), ("indsSclsNm", "indsSclsCd"),
)
ALIASES = {
    "카페": "커피전문점",
    "베이커리": "빵/도넛",
    "빵집": "빵/도넛",
}
SOUVENIR_SHOP_SUFFIXES = ("소품샵", "소품숍", "굿즈샵", "굿즈숍")


def _normalize(name: str) -> str:
    return "".join(name.split()).casefold()


def split_place_address(name: str) -> tuple[list[str], str]:
    parts = name.split()
    cities = ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종")
    if len(parts) < 2 or parts[0] not in cities:
        return [], name
    size = 2 if len(parts) > 2 and re.fullmatch(r"[가-힣]+(?:구|군)", parts[1]) else 1
    return parts[:size], " ".join(parts[size:])


@dataclass(frozen=True)
class PlaceAnchor:
    region_code: str
    district_name: str
    lat: float
    lng: float
    place_name: str | None = None


def resolve_place(name: str, settings: Settings, region_hint: str | None = None) -> PlaceAnchor | None:
    alias = PLACE_ALIASES.get(_normalize(name))
    address_prefix, place_name = split_place_address(name)
    query, expected, *required_address = alias or (
        name if address_prefix else " ".join(filter(None, (region_hint, name))), place_name, *address_prefix,
    )

    def get(endpoint, params):
        response = requests.get(
            endpoint, params=params, timeout=(3, 10), allow_redirects=False,
            headers={"Authorization": f"KakaoAK {settings.kakao_rest_api_key}"},
        )
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Unexpected Kakao place response")
        return response.json()

    params = {"query": query, "size": 15}
    if alias or name.strip().endswith("역"):
        params["category_group_code"] = "SW8"
    documents = []
    for page in range(1, 4):
        payload = get(KEYWORD_ENDPOINT, {**params, "page": page})
        documents.extend(payload["documents"])
        if payload["meta"]["is_end"]:
            break
    else:
        return None
    matches = {}
    main_branches = {}
    expected_name = _normalize(expected)
    for row in documents:
        label = row["place_name"]
        station = row.get("category_group_code") == "SW8"
        exact_name = label.split()[0] if station else label
        matched_name = _normalize(exact_name)
        exact = matched_name == expected_name or (station and _normalize(name).endswith(matched_name))
        main_branch = bool(address_prefix) and not station and matched_name == expected_name + "본점"
        if not (exact or main_branch):
            continue
        address = row["address_name"].split()
        if len(address) < 2 or not all(any(
            word == part or word in (part + "광역시", part + "특별시", part + "특별자치시")
            for word in address[:2]
        ) for part in required_address):
            continue
        identity = (*address[:2], _normalize(exact_name)) if station else (row["x"], row["y"])
        group = matches if exact else main_branches
        group.setdefault(identity, row)
    matches = matches or main_branches
    if len(matches) != 1:
        return None

    row = next(iter(matches.values()))
    lng, lat = float(row["x"]), float(row["y"])
    regions = get(COORD_REGION_ENDPOINT, {"x": lng, "y": lat})
    for region in regions["documents"]:
        if region["region_type"] == "B" and re.fullmatch(r"[0-9]{10}", region["code"]):
            district = " ".join((region["region_1depth_name"], region["region_2depth_name"])).strip()
            return PlaceAnchor(region["code"][:5], district, lat, lng, row["place_name"])
    return None


def resolve_region(name: str, settings: Settings) -> dict[str, str]:
    response = requests.get(
        ADDRESS_ENDPOINT,
        headers={"Authorization": f"KakaoAK {settings.kakao_rest_api_key}"},
        params={"query": name, "size": 30},
        timeout=(3, 10),
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("Unexpected address response")
    payload = response.json()
    matches = {}
    for item in payload["documents"]:
        if item["address_type"] != "REGION":
            continue
        label = item["address_name"]
        if not _normalize(label).endswith(_normalize(name)):
            continue
        address = item["address"]
        code = address.get("h_code") or ""
        if not re.fullmatch(r"[0-9]{10}", code):
            continue
        if not address["region_2depth_name"]:
            code = code[:2]
        elif not address["region_3depth_name"]:
            code = code[:5]
        matches[code] = label
    # An incomplete search cannot establish that a single match is unique.
    return matches if payload["meta"]["is_end"] else {}


def resolve_industry(
    name: str, settings: Settings,
    choose_code: Callable[[dict[str, str]], str | None] | None = None,
) -> dict[str, str]:
    response = requests.get(
        INDUSTRY_ENDPOINT,
        params={"ServiceKey": unquote(settings.store_api_key or ""), "type": "json"},
        timeout=(3, 10),
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("Unexpected industry response")
    payload = response.json()
    if str(payload["header"]["resultCode"]).zfill(2) != "00":
        raise ValueError("Industry catalog did not report success")

    wanted = _normalize(name)
    souvenir_shop = wanted.endswith(SOUVENIR_SHOP_SUFFIXES)
    alias = _normalize("G218" if souvenir_shop else ALIASES.get(wanted, wanted))
    exact_matches = defaultdict(dict)
    alias_matches = defaultdict(dict)
    catalog = {}
    for row in payload["body"]["items"]:
        for name_key, code_key in INDUSTRY_FIELDS:
            label, code = row[name_key], row[code_key]
            normalized = _normalize(label)
            if len(code) in (4, 6):
                catalog[code] = label
            if wanted in (code.casefold(), normalized):
                exact_matches[len(code)][code] = label
            if alias in (code.casefold(), normalized):
                alias_matches[len(code)][code] = label
    exact = exact_matches[max(exact_matches)] if exact_matches else {}
    fallback = exact or (alias_matches[max(alias_matches)] if alias_matches else {})
    if choose_code and catalog and (len(fallback) != 1 or souvenir_shop):
        chosen = choose_code(catalog)
        if chosen in catalog:
            return {chosen: catalog[chosen]}
    return fallback
