"""Chat requests and persistent session state."""
import sqlite3
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request

from backend.agent.graph import build_agent
from backend.agent.state import RentInput, RequestIntent
from backend.api.schemas import ChatRequest, ChatResult
from backend.events.logging_agent import LogSubscriber, save_events
from backend.events.publisher import EventPublisher
from backend.market_evidence import evidence_for
from backend.storage.repositories import ConcurrentSessionUpdate, get_session, save_run


router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("/sample", response_model=ChatResult)
def sample(request: Request):
    """Open the archived Suseongmot example without external services."""
    candidate = {
        "candidate_id": "sample:suseongmot", "name": "수성못", "district_code": "27260",
        "outcome": "needs_verification", "checks": {}, "recommended": False,
    }
    evidence = evidence_for(candidate)
    stores = evidence.get("stores")
    if not stores:
        raise HTTPException(503, "SAMPLE_UNAVAILABLE")
    candidate.update(
        lat=stores["center_lat"], lng=stores["center_lon"],
        competitor_count=stores["cafe_count"], search_radius_m=stores["radius_m"],
        count_scope="landmark_radius_in_searched_region",
        evidence={"historical_market": evidence},
    )
    analysis = {
        "conditions": {"industry": "카페", "region": "대구 수성못"},
        "candidates": [candidate], "warnings": [], "replan": [],
    }
    session_id, run_id = str(uuid4()), str(uuid4())
    save_run(request.app.state.settings.database_path, session_id, run_id, {}, analysis, None)
    return {
        "session_id": session_id, "run_id": run_id, "status": "completed",
        "message": "2026년 10월에 수집한 수성못 카페 분석 예시예요. 후보를 열면 당시 수집 자료와 PDF 근거를 볼 수 있어요.",
        "events": [], **analysis,
    }


@router.post("", response_model=ChatResult)
def chat(body: ChatRequest, request: Request):
    settings = request.app.state.settings
    path = settings.database_path
    session_id = str(body.session_id or uuid4())
    old, revision = {}, None
    if body.session_id is not None:
        existing = get_session(path, session_id)
        if existing is None:
            raise HTTPException(404, "SESSION_NOT_FOUND")
        old, revision = existing
    known = set(old.get("candidate_ids", []))
    if any(entry.candidate_id not in known for entry in body.rent_inputs):
        raise HTTPException(422, "INVALID_RENT_CANDIDATE")

    rents = {entry["candidate_id"]: RentInput.model_validate(entry) for entry in old.get("rent_inputs", [])}
    rents.update({entry.candidate_id: entry for entry in body.rent_inputs})
    run_id = str(uuid4())
    publisher = EventPublisher(session_id, run_id)
    logger = LogSubscriber()
    publisher.subscribe(logger.collect)
    state = {"message": body.message, "rent_inputs": list(rents.values())}
    if old.get("intent"):
        state["previous_intent"] = RequestIntent.model_validate(old["intent"])
        state["previous_industry"] = old.get("resolved_industry") or {}
    result = build_agent(settings, publisher.publish).invoke(state)
    candidates = []
    for row in result.get("lookup_results", []):
        candidate = {
            **row["candidate"], "checks": row["checks"], "outcome": row["outcome"],
            "recommended": row["recommended"], "rent_input": row["rent_input"],
            "evidence": {"candidate_source": row["candidate_source"],
                         "market_stats": row["market_stats"], "nearby_stations": row["nearby_stations"],
                         "nearby_facilities": row["nearby_facilities"], "accessibility": row["accessibility"]},
        }
        if row["outcome"] == "not_met":
            candidate["exclusion_reason"] = "CONSTRAINT_NOT_MET"
            candidate["failed_constraints"] = [
                field for field, check in row["checks"].items() if check["status"] == "not_met"
            ]
        candidate["evidence"]["historical_market"] = evidence_for(candidate)
        candidates.append(candidate)
    top_id = result.get("top_candidate_id")
    candidates.sort(key=lambda row: (
        row["candidate_id"] != top_id, not row["recommended"],
        row["outcome"] == "not_met", row["competitor_count"],
    ))
    intent = result["intent"].model_dump(mode="json") if "intent" in result else old.get("intent")
    resolved_industry = {key: result[key] for key in ("industry_code", "industry_name") if key in result}
    if not resolved_industry and intent == old.get("intent"):
        resolved_industry = old.get("resolved_industry") or {}
    latest_ids = [row["candidate_id"] for row in candidates] if "lookup_results" in result else list(known)
    retained_rents = [rents[identifier].model_dump(mode="json") for identifier in latest_ids if identifier in rents]
    analysis = {
        "conditions": intent, "candidates": candidates, "warnings": result.get("warnings", []),
        "replan": result.get("replan", []),
    }
    try:
        save_run(path, session_id, run_id,
                 {"intent": intent, "resolved_industry": resolved_industry,
                  "candidate_ids": latest_ids, "rent_inputs": retained_rents},
                 analysis, revision)
    except ConcurrentSessionUpdate:
        raise HTTPException(409, "SESSION_CHANGED") from None
    try:
        save_events(path, logger.events)
    except sqlite3.Error:
        analysis["warnings"].append("LOG_STORAGE_UNAVAILABLE")
    return {
        "session_id": session_id, "run_id": run_id, "message": result["reply"],
        "status": result["status"], "events": publisher.events, **analysis,
    }
