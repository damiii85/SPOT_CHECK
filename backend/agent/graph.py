"""Build a LangGraph for one location recommendation request."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
import json
from pathlib import Path
import re
from time import perf_counter

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from openai import OpenAIError
from pydantic import ValidationError
import requests

from backend.agent.constraints import _distance_m, evaluate_candidate
from backend.agent.resolution import PLACE_RADIUS_M, resolve_industry, resolve_place, resolve_region, split_place_address
from backend.agent.state import AgentState, RequestIntent
from backend.config import Settings
from backend.tools.bus_stops import RADIUS_M as ACCESS_RADIUS_M
from backend.tools.registry import build_registry


MAX_CANDIDATES = 10
PROMPT = """사용자 메시지를 분석해 JSON 객체를 반환하세요.
intent는 입지 추천 요청이면 recommend, 인사나 사용법 질문이면 help입니다.
analysis_basis는 요청이 새 입지 검색이면 location_search, 직전 조건 변경이면 condition_update,
사용법이나 인사면 usage_question입니다.
region과 industry는 요청에 나온 지역명과 업종명입니다. 생략된 값은 null로 두세요.
동성로, 홍대, 성수 같은 지명은 행정구역으로 바꾸지 말고 원래 이름을 유지하세요.
사용자가 경복궁·시장·공원·학교·건물 등 특정 장소를 거리 기준점으로 지정하면 landmark에 장소명을,
max_landmark_distance_m에 그 장소 기준 반경을 적으세요. 시·구를 별도로 말한 경우에만 region을 채우세요.
일반적인 '지하철역에서 50m'는 역 거리 조건입니다. 이름이 명시된 역을 직접 기준점으로 지정하면 landmark입니다.
max_station_distance_m은 명시한 역 거리 상한(미터)입니다.
max_monthly_rent_krw는 명시한 월세 상한(원)입니다. 보증금은 포함하지 마세요.
코드를 추측하거나 사용자가 말하지 않은 제약을 추가하지 마세요."""

PROMPT += """
allow_adjacent는 사용자가 인접 지역 탐색을 허용하거나 금지했을 때만 true/false입니다.
alternate_regions는 사용자가 대안으로 지정한 지역 목록입니다.
max_candidates는 사용자가 요청한 후보 수입니다(1~50).
reference_date는 명시한 데이터 조회 기준일이고 visit_date는 명시한 답사일입니다. 날짜 형식은 YYYY-MM-DD입니다.
prefer_fewer_competitors는 동종 점포가 적은 곳을 선호한다고 명시한 경우 true입니다.
facility_categories는 요청에 명시된 시설의 카카오 코드 목록입니다(최대 3개).
편의점 CS2, 주차장 PK6, 학교 SC4, 대형마트 MT1, 병원 HP8, 약국 PM9, 은행 BK9를 사용하세요.
후속 요청이면 변경된 조건만 반환하고, 제거를 명시한 조건의 필드 이름은 clear_conditions에 넣으세요.
제거할 조건이 없으면 clear_conditions는 빈 배열 []입니다."""


def _analyze(message: str, settings: Settings, previous: RequestIntent | None = None) -> RequestIntent:
    model = ChatOpenAI(
        api_key=settings.gms_api_key, base_url=settings.gms_base_url, model=settings.gms_model,
        timeout=20, max_retries=1,
    )
    parser = model.with_structured_output(RequestIntent, method="json_mode", include_raw=True)
    if previous:
        context = previous.model_dump_json(exclude_none=True)
        message = f"이전 조건(JSON): {context}\n새 요청: {message}"
    result = parser.invoke([("system", PROMPT), ("human", message)])
    if not isinstance(result["parsed"], RequestIntent):
        raise ValueError("Invalid request analysis")
    return result["parsed"]


def _choose_top_candidate(rows: list[dict], settings: Settings) -> dict:
    if len(rows) < 2 or not all((settings.gms_api_key, settings.gms_base_url, settings.gms_model)):
        return rows[0]

    facts = [
        {
            "index": index,
            "competitor_count": row["candidate"]["competitor_count"],
            "count_scope": row["candidate"].get("count_scope"),
            "search_radius_m": row["candidate"].get("search_radius_m"),
            "checks": row["checks"],
            "accessibility": row.get("accessibility"),
        }
        for index, row in enumerate(rows)
    ]
    try:
        model = ChatOpenAI(
            api_key=settings.gms_api_key, base_url=settings.gms_base_url,
            model=settings.gms_model, timeout=8, max_retries=0,
        )
        response = model.bind(response_format={"type": "json_object"}).invoke([
            ("system", "상권 후보 중 한 곳을 고르세요. 확인된 월세, 비교 가능한 동종 점포 수, "
                       "확인된 대중교통 접근성을 고려하세요. "
                       "자료가 없거나 비교가 어려우면 첫 후보를 고르세요. "
                       'JSON 형식 {"index": 정수}만 반환하세요.'),
            ("human", json.dumps(facts, ensure_ascii=False)),
        ])
        index = json.loads(response.content).get("index")
        if type(index) is int and 0 <= index < len(rows):
            return rows[index]
    except (OpenAIError, ValueError, TypeError, AttributeError):
        # Keep the results available if the model or its selection is unavailable.
        pass
    return rows[0]


def _choose_industry_code(name: str, message: str, catalog: dict[str, str], settings: Settings) -> str | None:
    try:
        model = ChatOpenAI(
            api_key=settings.gms_api_key, base_url=settings.gms_base_url,
            model=settings.gms_model, timeout=8, max_retries=0,
        )
        result = model.bind(response_format={"type": "json_object"}).invoke([
            ("system", "상가 업종 코드를 분류하세요. 요청에서 판매하려는 주요 상품을 근거로 "
                       "공식 목록에서 가장 가까운 중분류나 소분류 코드 하나를 선택하세요. "
                       "예를 들어 애니메이션 굿즈라도 피규어 중심이면 장난감, 스티커·문구 중심이면 문구 업종을 검토하세요. "
                       "소품샵처럼 범위가 넓고 "
                       "대표 상품이 없으면 무리해서 좁히지 마세요. 코드 선택이 어렵거나 상품 정보가 "
                       '부족하면 null을 반환하세요. JSON 형식 {"code": 문자열 또는 null}만 반환하세요.'),
            ("human", json.dumps({"업종": name, "요청": message, "공식 목록": catalog}, ensure_ascii=False)),
        ])
        code = json.loads(result.content).get("code")
        return code if isinstance(code, str) else None
    except (OpenAIError, ValueError, TypeError, AttributeError):
        return None


def _accessibility(candidate, rail, bus):
    stations = None
    nearest = None
    if rail["ok"]:
        stations = {}
        for place in rail["data"]["places"]:
            distance = _distance_m(candidate["lat"], candidate["lng"], place)
            if distance > ACCESS_RADIUS_M:
                continue
            name = re.sub(r"(?<=역)\s+.*$", "", place["name"])
            stations[name] = min(distance, stations.get(name, distance))
        if stations:
            name = min(stations, key=stations.get)
            nearest = {"name": name, "distance_m": round(stations[name])}
    return {
        "radius_m": ACCESS_RADIUS_M,
        "station_names": sorted(stations, key=stations.get) if stations is not None else None,
        "station_count": len(stations) if stations is not None else None,
        "station_has_more": rail["ok"] and rail["data"].get("has_more", False),
        "nearest_station": nearest,
        "bus_stop_count": bus["data"]["count"] if bus and bus["ok"] else None,
    }


def _simple_location_request(message: str) -> RequestIntent | None:
    landmark = re.match(
        r"^\s*([가-힣A-Za-z0-9][가-힣A-Za-z0-9· -]{0,99}?)\s+(?:인근|근처|주변|기준)\s*"
        r"(\d{1,5})\s*(?:m|미터)\s*이내(?:에서|에)?\s*"
        r"([가-힣][가-힣 ]{0,49}?)(?:을|를)?\s*(?=(?:열고|하고|차리고|창업하고)\s*싶)",
        message,
    )
    opening = landmark or re.match(
        r"^\s*(대구\s*동성로|서울\s*홍대|서울\s*성수|동성로|홍대|성수|(?:서울|부산|대구|인천|광주|대전|울산)\s+[가-힣]+구)"
        r"\s*(?:에서|근처에서|주변에서)\s*(카페|베이커리|빵집)(?:를|을)?",
        message,
    )
    if not opening:
        return None
    rest = message[opening.end():]
    distance = re.search(r"(?:지하철역|역)\s*(?:에서|까지|기준)?\s*(?:직선거리\s*)?(\d+)\s*(?:m|미터)\s*이내", rest)
    rent = re.search(r"월세(?:는|가|를|\s*상한(?:은)?)?\s*([\d,]+)\s*(만\s*원|원)\s*이하", rest)
    if (re.search(r"(?:\d\s*(?:m|미터|km)|지하철)", rest) and not distance
            or "월세" in rest and not rent):
        return None
    for match in (distance, rent):
        if match:
            rest = rest.replace(match[0], "", 1)
    rest = re.sub(r"[\s.,!?]", "", rest)
    if not re.fullmatch(
        r"(?:(?:열고|하고|차리고|창업하고)싶(?:어요|어)|(?:열|할|차릴|창업할)거(?:야|예요)"
        r"|입지|를|로|이고|이며|찾아주세요|추천해주세요|추천해줘)*",
        rest,
    ):
        return None
    try:
        return RequestIntent(
            intent="recommend",
            region=None if landmark else opening[1],
            landmark=landmark[1] if landmark else None,
            max_landmark_distance_m=int(landmark[2]) if landmark else None,
            industry=landmark[3].strip() if landmark else opening[2],
            max_station_distance_m=int(distance[1]) if distance else None,
            max_monthly_rent_krw=(
                int(rent[1].replace(",", "")) * (10000 if rent[2].startswith("만") else 1)
                if rent else None
            ),
        )
    except ValidationError:
        return None


def build_agent(settings: Settings, publish=None):
    tools = build_registry()
    adjacent = json.loads((Path(__file__).resolve().parents[1] / "data" / "adjacent_regions.json").read_text(encoding="utf-8-sig"))

    def emit(kind, **payload):
        if publish is not None:
            publish(kind, **payload)

    def tracked(node):
        @wraps(node)
        def run(state):
            emit("stage_started", stage=node.__name__)
            try:
                return node(state)
            finally:
                emit("stage_finished", stage=node.__name__)
        return run

    @tracked
    def analyze(state: AgentState) -> dict:
        previous = state.get("previous_intent")
        message = state["message"]
        if previous and previous.landmark:
            clarified = message.strip().rstrip(".").strip()
            address, place_name = split_place_address(clarified)
            _, previous_name = split_place_address(previous.landmark)
            if address and place_name == previous_name and len(clarified) <= 100:
                emit("decision", stage="analyze", intent="recommend", reason="landmark_address_clarification")
                return {"intent": previous.model_copy(update={"landmark": clarified})}
        distance_update = re.fullmatch(
            r"\s*(?:(?P<station>(?:지하철)?역(?:\s*거리)?)|인근|반경|거리)?(?:만|를)?\s*"
            r"(?P<distance>\d{1,5})\s*(?:m|미터)\s*"
            r"(?:이내(?:에서)?(?:는)?|로|으로)?\s*(?:(?:로|으로)?\s*바꿔\s*줘(?:요)?|면(?:요)?)?"
            r"[.!?]?\s*",
            message, re.IGNORECASE,
        )
        if previous and previous.industry and (previous.region or previous.landmark) and distance_update:
            distance = int(distance_update["distance"])
            if 1 <= distance <= 20000:
                field = (
                    "max_landmark_distance_m" if previous.landmark and not distance_update["station"]
                    else "max_station_distance_m"
                )
                emit("decision", stage="analyze", intent="recommend", reason="explicit_distance_update")
                return {
                    "intent": previous.model_copy(update={field: distance}),
                    **state.get("previous_industry", {}),
                }
        intent = _simple_location_request(message)
        reason = "structured_request_analysis"
        if intent:
            previous = None
            reason = "explicit_request_pattern"
        else:
            industry_update = re.fullmatch(
                r"\s*([가-힣A-Za-z0-9· ]{0,90}(?:소품|굿즈)[샵숍])(?:을|를)?\s*"
                r"(?:(?:하고|열고|차리고)\s*싶(?:어요|어)|하(?:려|려고)|할려고)(?:요)?\s*[.!?]?\s*",
                message,
            )
            if previous and (previous.region or previous.landmark) and industry_update:
                industry = industry_update[1].strip()
                emit("decision", stage="analyze", intent="recommend", reason="explicit_industry_update")
                return {
                    "intent": previous.model_copy(update={"industry": industry}),
                    **(state.get("previous_industry", {}) if industry == previous.industry else {}),
                }
            try:
                if all((settings.gms_api_key, settings.gms_base_url, settings.gms_model)):
                    intent = _analyze(message, settings, previous)
            except (OpenAIError, ValidationError, ValueError):
                pass
        if intent is None:
            return {"status": "partial", "reply": "입지 검색을 시작하기 전에 요청 분석에 실패했습니다. 잠시 후 다시 시도해 주세요.",
                    "warnings": ["REQUEST_ANALYSIS_UNAVAILABLE"]}
        basis = intent.analysis_basis or (
            "usage_question" if intent.intent == "help" else "condition_update" if previous else "location_search"
        )
        emit("decision", stage="analyze", intent=intent.intent, reason=reason, basis=basis)
        if intent.intent == "help":
            return {"status": "completed", "reply": "창업 희망 지역과 업종을 알려 주세요. 월세 상한이나 역 거리 조건도 지정할 수 있습니다."}
        if previous:
            updates = intent.model_dump(exclude_none=True, exclude={"clear_conditions"})
            updates.update(dict.fromkeys(intent.clear_conditions))
            if intent.region and intent.region != previous.region and intent.alternate_regions is None:
                updates["alternate_regions"] = None
            if intent.region and intent.region != previous.region and intent.landmark is None:
                updates.update(landmark=None, max_landmark_distance_m=None)
            if "landmark" in intent.clear_conditions:
                updates["max_landmark_distance_m"] = None
            intent = previous.model_copy(update=updates)
        if not (intent.region or intent.landmark) or not intent.industry:
            return {"intent": intent, "status": "needs_input", "reply": "조회할 지역과 업종을 구체적으로 알려 주세요."}
        return {"intent": intent}

    @tracked
    def resolve(state: AgentState) -> dict:
        if not settings.store_api_key or not settings.kakao_rest_api_key:
            return {"status": "partial", "reply": "지역·업종 조회 서비스 설정을 확인해 주세요.",
                    "warnings": ["MISSING_API_KEY"]}
        intent = state["intent"]
        try:
            regions = resolve_region(intent.region, settings) if intent.region else {}
            anchor_name = intent.landmark or (intent.region if not regions else None)
            anchor = (
                resolve_place(anchor_name, settings, intent.region) if intent.landmark
                else resolve_place(anchor_name, settings) if anchor_name else None
            )
            if intent.landmark and not anchor:
                return {"status": "needs_input", "reply": "기준 장소를 특정할 수 없습니다. 시·구와 정확한 장소 이름을 알려 주세요."}
            if intent.landmark and regions and not any(anchor.region_code.startswith(code) for code in regions):
                return {"status": "needs_input", "reply": "기준 장소와 요청 지역이 서로 다릅니다. 장소 이름과 지역을 확인해 주세요."}
            if anchor:
                regions = {anchor.region_code: anchor.district_name}
            choose_code = None
            if all((settings.gms_api_key, settings.gms_base_url, settings.gms_model)):
                choose_code = partial(_choose_industry_code, intent.industry, state["message"], settings=settings)
            if "industry_code" in state and "industry_name" in state:
                industries = {state["industry_code"]: state["industry_name"]}
            else:
                industries = resolve_industry(intent.industry, settings, choose_code=choose_code)
        except (requests.RequestException, KeyError, TypeError, ValueError):
            return {"status": "partial", "reply": "지역 또는 업종 코드 조회에 실패했습니다."}
        if len(regions) != 1:
            options = ", ".join(list(regions.values())[:5])
            return {"status": "needs_input", "reply": "지역을 특정할 수 없습니다. 시·구 또는 가까운 역 이름을 함께 알려 주세요." + (f" 후보 지역은 {options}입니다." if options else "")}
        if len(industries) != 1:
            return {"status": "needs_input", "reply": "어떤 상품을 주로 판매할 예정인가요? 요청에 대표 상품을 함께 적어 주세요."}
        industry_code, industry_name = next(iter(industries.items()))
        region_code = next(iter(regions))
        search_args = {"region_code": region_code, "industry_code": industry_code}
        if intent.reference_date:
            search_args["reference_date"] = intent.reference_date.isoformat()
        if intent.max_station_distance_m or anchor:
            search_args["include_store_points"] = True
        plan = {
            "search_candidates": {"arguments": search_args},
            "get_market_stats": {"after": ["search_candidates"], "from_result": {"region_code": "candidate.district_code"}},
            "search_nearby": {"after": ["search_candidates"], "from_result": {"lat": "candidate.lat", "lng": "candidate.lng"}},
        }
        if settings.tago_api_key:
            plan["count_bus_stops"] = plan["search_nearby"]
        emit("plan_created", steps=plan)
        return {
            "region_code": region_code,
            "place_anchor": anchor,
            "industry_code": industry_code,
            "industry_name": industry_name,
            "plan": plan,
        }

    @tracked
    def execute(state: AgentState) -> dict:
        intent = state["intent"]
        rents = {rent.candidate_id: rent for rent in state.get("rent_inputs", [])}
        evidence, warnings, history = [], [], []
        reviewed_ids = set()
        primary = state["region_code"]
        cache = {}
        reference_notice = None

        def invoke(name, arguments):
            started = perf_counter()
            result = tools[name].invoke(arguments, settings)
            return result, round((perf_counter() - started) * 1000)

        def submit(pool, name, arguments):
            key = (name, tuple(sorted(arguments.items())))
            if key in cache:
                emit("tool_reused", tool=name, arguments=arguments)
                return cache[key]
            emit("tool_started", tool=name, arguments=arguments)
            future = pool.submit(invoke, name, arguments)
            cache[key] = (future, name)
            return cache[key]

        recorded = set()

        def collect(item):
            future, name = item
            result, duration = future.result()
            if future not in recorded:
                recorded.add(future)
                code = result.get("error", {}).get("code")
                data = result.get("data", {})
                summary = {key: len(data[key]) for key in ("places", "candidates", "metrics") if key in data}
                if "count" in data:
                    summary["count"] = data["count"]
                emit("tool_finished", tool=name, ok=result["ok"], code=code,
                     duration_ms=duration, result=summary if result["ok"] else {"code": code})
                if code and code not in warnings:
                    warnings.append(code)
            return result

        def lookup(pool, region):
            nonlocal reference_notice
            distance_limit = intent.max_station_distance_m
            anchor = state.get("place_anchor") if region == primary else None
            arguments = {**state["plan"]["search_candidates"]["arguments"], "region_code": region}
            result = collect(submit(pool, "search_candidates", arguments))
            if not result["ok"]:
                return result["error"]["code"]
            if intent.reference_date and region == primary:
                period = result["data"].get("actual_reference_period") or "제공처에서 조회 시점 미제공"
                reference_notice = f"상가정보는 요청 기준일({intent.reference_date})의 자료를 지정할 수 없어 최신 목록을 조회했어요(공급처 기준: {period})."
            neighborhoods = result["data"]["candidates"]
            candidates = neighborhoods
            station_evidence = {}
            if anchor and intent.landmark:
                radius = intent.max_landmark_distance_m or PLACE_RADIUS_M
                points = [point for row in neighborhoods for point in row.get("store_points", [])]
                candidates = [{
                    "candidate_id": f"landmark:{region}:{anchor.lat:.6f}:{anchor.lng:.6f}",
                    "name": anchor.place_name or intent.landmark, "region_code": region,
                    "district_code": anchor.region_code, "district_name": anchor.district_name,
                    "lat": anchor.lat, "lng": anchor.lng,
                    "competitor_count": sum(_distance_m(anchor.lat, anchor.lng, point) <= radius for point in points),
                    "count_scope": "landmark_radius_in_searched_region", "search_radius_m": radius,
                }]
            elif distance_limit:
                # Neighborhood coordinates are only used to discover stations over a wider area.
                points = [point for row in neighborhoods for point in row.get("store_points", [])]
                seed_rows = neighborhoods[:MAX_CANDIDATES]
                if anchor:
                    seed_rows = [{"lat": anchor.lat, "lng": anchor.lng,
                                  "district_code": anchor.region_code, "district_name": anchor.district_name}]
                seeds = [
                    (row, submit(pool, "search_nearby", {
                        "lat": row["lat"], "lng": row["lng"],
                        "category": "SW8", "radius_m": PLACE_RADIUS_M if anchor else max(1500, distance_limit),
                    }))
                    for row in seed_rows
                ]
                if not anchor and len(neighborhoods) > len(seeds):
                    warnings.append("역 검색은 조회된 행정동 중 최대 10곳의 주변을 대상으로 진행했습니다.")
                districts = {row["district_name"].split()[-1]: row for row in neighborhoods
                             if row.get("district_name")}
                candidates = []
                for seed, pending_stations in seeds:
                    station_result = collect(pending_stations)
                    for place in station_result.get("data", {}).get("places", []):
                        if anchor and _distance_m(anchor.lat, anchor.lng, place) > PLACE_RADIUS_M:
                            continue
                        place_id = "station:" + place["place_id"]
                        if place_id in station_evidence:
                            continue
                        district = next((districts[part] for part in place["address"].split()
                                         if part in districts), None)
                        if districts and district is None:
                            continue
                        district = district or seed
                        candidates.append({
                            "candidate_id": place_id, "name": place["name"],
                            "region_code": region, "district_code": district["district_code"],
                            "district_name": district.get("district_name", ""),
                            "lat": place["lat"], "lng": place["lng"],
                            "competitor_count": sum(
                                _distance_m(place["lat"], place["lng"], point) <= distance_limit
                                for point in points
                            ),
                            "count_scope": "station_radius_in_searched_region",
                            "search_radius_m": distance_limit,
                        })
                        station_evidence[place_id] = {
                            **station_result, "data": {"places": [place], "has_more": False},
                        }
                candidates.sort(key=lambda row: (row["competitor_count"], row["name"]))
            elif anchor:
                candidates = []
                for row in neighborhoods:
                    points = [point for point in row.get("store_points", [])
                              if _distance_m(anchor.lat, anchor.lng, point) <= PLACE_RADIUS_M]
                    if not points:
                        continue
                    candidate = {key: value for key, value in row.items() if key != "store_points"}
                    candidate.update(
                        lat=sum(point["lat"] for point in points) / len(points),
                        lng=sum(point["lng"] for point in points) / len(points),
                        competitor_count=len(points),
                        count_scope="place_radius_in_searched_region",
                    )
                    candidates.append(candidate)
            # Previously entered rents must remain usable even when the lookup is capped.
            candidates = sorted(candidates, key=lambda row: row.get("candidate_id") not in rents)
            if len(candidates) > MAX_CANDIDATES:
                warnings.append(f"{region} 후보 {len(candidates)}곳 중 최대 {MAX_CANDIDATES}곳을 상세 조회했습니다.")
            pending = []
            for candidate in candidates[:MAX_CANDIDATES]:
                candidate_id = candidate.get("candidate_id")
                if candidate_id and candidate_id in reviewed_ids:
                    continue
                if candidate_id:
                    reviewed_ids.add(candidate_id)
                province = candidate["district_code"][:2]
                stats_args = {"region_code": province, "include_land_price": True}
                if intent.reference_date:
                    stats_args["reference_date"] = intent.reference_date.isoformat()
                stats = submit(pool, "get_market_stats", stats_args)
                station = None if candidate_id in station_evidence else submit(pool, "search_nearby", {
                    "lat": candidate["lat"], "lng": candidate["lng"],
                    "category": "SW8", "radius_m": intent.max_station_distance_m or 1000,
                })
                facilities = {
                    category: submit(pool, "search_nearby", {
                        "lat": candidate["lat"], "lng": candidate["lng"],
                        "category": category, "radius_m": 1000,
                    })
                    for category in dict.fromkeys(intent.facility_categories or [])
                    if category != "SW8"
                }
                coordinates = {"lat": candidate["lat"], "lng": candidate["lng"]}
                rail_access = submit(pool, "search_nearby", {
                    **coordinates, "category": "SW8", "radius_m": ACCESS_RADIUS_M,
                })
                bus_access = submit(pool, "count_bus_stops", coordinates) if settings.tago_api_key else None
                pending.append((candidate, stats, station, facilities, rail_access, bus_access))
            for candidate, stats, station_lookup, facilities, rail_access, bus_access in pending:
                market = collect(stats)
                station = collect(station_lookup) if station_lookup else station_evidence[candidate.get("candidate_id")]
                rent = rents.get(candidate.get("candidate_id"))
                checks, outcome = evaluate_candidate(candidate, station, intent, rent)
                evidence.append({
                    "candidate": candidate, "candidate_source": result["source"],
                    "market_stats": market, "nearby_stations": station,
                    "nearby_facilities": {category: collect(item) for category, item in facilities.items()},
                    "accessibility": _accessibility(candidate, collect(rail_access), collect(bus_access) if bus_access else None),
                    "checks": checks, "outcome": outcome,
                    "monthly_rent_status": checks.get("monthly_rent_krw", {}).get("status"),
                    "rent_input": rent.model_dump(mode="json") if rent else None,
                })
            return None

        def met():
            return any(row["outcome"] == "met" for row in evidence)

        with ThreadPoolExecutor(max_workers=4) as pool:
            error = lookup(pool, primary)
            primary_error = error
            if not met() and error is None and not intent.landmark:
                alternatives = []
                for name in intent.alternate_regions or []:
                    try:
                        matches = resolve_region(name, settings)
                    except (requests.RequestException, KeyError, TypeError, ValueError):
                        matches = {}
                    if len(matches) == 1:
                        alternatives.extend(matches)
                    else:
                        warnings.append("대체 지역을 식별하지 못했습니다.")
                if intent.allow_adjacent:
                    centers = adjacent["centers"]
                    center = centers.get(primary)
                    fallback = sorted(
                        adjacent["neighbors"].get(primary, []),
                        key=lambda code: (
                            _distance_m(center["lat"], center["lng"], centers[code])
                            if center and code in centers else float("inf"), code,
                        ),
                    )
                    alternatives.extend(fallback)
                    if not fallback:
                        warnings.append("이 지역의 자동 인접 탐색 자료가 없습니다. 대체 지역을 직접 지정해 주세요.")
                remaining = [code for code in dict.fromkeys(alternatives) if code != primary]
                for region in remaining[:3]:
                    step = {"round": len(history) + 1, "region_code": region, "reason": "no_matching_candidate"}
                    history.append(step)
                    emit("replan", **step, next_tool="search_candidates",
                         arguments={**state["plan"]["search_candidates"]["arguments"], "region_code": region})
                    error = lookup(pool, region)
                    if met() or error == "MISSING_API_KEY":
                        break
                if history:
                    reason = "match_found" if met() else ("missing_api_key" if error == "MISSING_API_KEY" else ("limit_reached" if len(history) == 3 else "regions_exhausted"))
                    emit("replan_finished", reason=reason)
                    history[-1]["stop_reason"] = reason
                    if not met():
                        warnings.append("대체 지역 탐색을 종료했습니다. " + ("최대 3회에 도달했습니다." if reason == "limit_reached" else "추가 조회 가능 범위를 확인해 주세요."))

        matching = sorted(
            (row for row in evidence if row["outcome"] == "met"),
            key=lambda row: row["candidate"].get("competitor_count", 0),
        )
        selected = matching[:intent.max_candidates or MAX_CANDIDATES]
        for row in evidence:
            row["recommended"] = row in selected
        if any(row["monthly_rent_status"] == "needs_verification" for row in evidence):
            warnings.append("개별 월세를 확인해야 예산 충족 여부를 판단할 수 있습니다.")
        provisional = sorted(
            (row for row in evidence if row["outcome"] == "needs_verification"
             and {key for key, check in row["checks"].items() if check["status"] != "met"}
             == {"monthly_rent_krw"}),
            key=lambda row: row["candidate"]["competitor_count"],
        )
        choices = selected or provisional[:intent.max_candidates or MAX_CANDIDATES]
        top = (choices[0] if intent.prefer_fewer_competitors else _choose_top_candidate(choices, settings)) if choices else None
        if primary_error and not evidence:
            reply = "외부 데이터 조회에 실패해 후보를 확인하지 못했어요. 잠시 후 같은 조건으로 다시 시도해 주세요."
        elif selected:
            reply = f"조건을 충족한 후보 {len(selected)}곳을 추천합니다."
        elif choices:
            reply = f"개별 월세 확인이 필요한 답사 후보 {len(choices)}곳을 찾았습니다."
        else:
            reply = "조회 범위에서 조건 충족이 확인된 후보가 없습니다."
        if not primary_error and state.get("place_anchor") and intent.landmark:
            anchor = state["place_anchor"]
            reply = f"{anchor.place_name or intent.landmark} 기준 반경 {intent.max_landmark_distance_m or PLACE_RADIUS_M}m를 분석했습니다. {reply}"
        elif not primary_error and state.get("place_anchor"):
            reply = f"{intent.region} 기준점 반경 1km를 우선 분석했습니다. {reply}"
        if top:
            candidate = top["candidate"]
            label = "1순위 상권" if selected else "우선 답사 후보"
            count = candidate["competitor_count"]
            reasons = [f"조회 범위에서 동종 점포 {count:,}곳이 확인됐어요"]
            comparable_counts = [
                row["candidate"]["competitor_count"] for row in choices
                if row["candidate"].get("region_code") == candidate.get("region_code")
                and row["candidate"].get("count_scope") == candidate.get("count_scope")
                and row["candidate"].get("search_radius_m") == candidate.get("search_radius_m")
            ]
            if count == min(comparable_counts) and count < max(comparable_counts):
                reasons[0] = f"같은 기준으로 비교한 후보 중 동종 점포 수가 {count:,}곳으로 가장 적어요"
            if intent.max_station_distance_m:
                reasons.append(f"역 기준 {intent.max_station_distance_m:,}m 이내 탐색 조건을 충족해요")
            access = top["accessibility"]
            transit = []
            if access["station_names"] is not None:
                station_count = access["station_count"]
                suffix = " 이상" if access["station_has_more"] else ""
                names = ", ".join(access["station_names"])
                transit.append(f"지하철역 {station_count}개{suffix}" + (f"({names})" if names else ""))
            if access["bus_stop_count"] is not None:
                transit.append(f"버스정류장 {access['bus_stop_count']}개")
            if transit:
                reasons.append(f"기준점 반경 {ACCESS_RADIUS_M}m에 " + ", ".join(transit) + "이 확인됐어요")
            if nearest := access["nearest_station"]:
                distance = nearest["distance_m"]
                reasons.append(f"가장 가까운 역은 {nearest['name']}이고 기준점에서 직선거리 약 {distance}m예요")
            if access["bus_stop_count"] is None:
                reasons.append("버스정류장 수는 확인하지 못했어요")
            if rent := top["checks"].get("monthly_rent_krw"):
                if rent["status"] == "met":
                    reasons.append(f"확인된 월세 {rent['actual']:,}원이 예산 이내예요")
                else:
                    reasons.append("예산 충족 여부는 개별 매물 월세를 확인해야 해요")
            name = candidate["name"]
            if candidate["candidate_id"].startswith("station:") and not name.endswith("인근"):
                name += " 인근"
            compared = " · ".join(dict.fromkeys(row["candidate"]["name"] for row in choices))
            comparison = f" 비교한 후보는 {compared}입니다." if len(choices) > 1 else ""
            reply = f"{label}로 {name}을 추천드려요.{comparison} " + ". ".join(reasons) + ". " + reply
        code = state["industry_code"]
        level = {2: "대분류", 4: "중분류", 6: "소분류"}[len(code)]
        if not primary_error:
            reply += f" 점포 수는 {level} ‘{state['industry_name']}’({code}) 기준으로 집계했어요."
        if reference_notice:
            reply += " " + reference_notice
        return {
            "status": "partial" if warnings else "completed",
            "reply": reply,
            "top_candidate_id": top["candidate"]["candidate_id"] if top else None,
            "lookup_results": evidence, "warnings": warnings, "replan": history,
        }

    graph = StateGraph(AgentState)
    graph.add_node("analyze", analyze)
    graph.add_node("resolve", resolve)
    graph.add_node("execute", execute)
    graph.add_edge(START, "analyze")
    graph.add_conditional_edges("analyze", lambda state: "status" not in state, {True: "resolve", False: END})
    graph.add_conditional_edges("resolve", lambda state: "status" not in state, {True: "execute", False: END})
    graph.add_edge("execute", END)
    return graph.compile()
