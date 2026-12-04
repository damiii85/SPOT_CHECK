"""Exercise chat, reports and logs through the ASGI API."""
from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.agent.constraints import evaluate_candidate
from backend.agent.resolution import PlaceAnchor
from backend.agent.state import RentInput, RequestIntent
from backend.config import Settings
from backend.main import app


class BackendTests(unittest.TestCase):
    def test_spotcheck_page_and_legacy_redirect(self):
        page = self.client.get("/spotcheck")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["cache-control"], "no-cache")
        self.assertIn('id="conversation"', page.text)
        self.assertEqual(self.client.get("/spotcheck/app.js").status_code, 200)
        for path in ("/frontend", "/frontend/"):
            redirect = self.client.get(path, follow_redirects=False)
            self.assertEqual(redirect.status_code, 308)
            self.assertEqual(redirect.headers["location"], "/spotcheck/")

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.settings = Settings(
            Path(folder) / "test.sqlite3", store_api_key="store", kakao_rest_api_key="map",
            gms_api_key="llm", gms_base_url="https://example.com", gms_model="example",
        )
        self.enterContext(patch("backend.main.load_settings", return_value=self.settings))
        self.client = self.enterContext(TestClient(app, raise_server_exceptions=False))
        self.analyze = self.enterContext(patch("backend.agent.graph._analyze"))
        self.analyze.return_value = RequestIntent(
            intent="recommend", region="region", industry="industry",
            max_station_distance_m=500, max_monthly_rent_krw=2000000,
        )
        self.regions = self.enterContext(patch("backend.agent.graph.resolve_region", return_value={"11440": "region"}))
        self.enterContext(patch("backend.agent.graph.resolve_industry", return_value={"I21201": "industry"}))
        candidate = {"candidate_id": "station:sample", "district_code": "11440", "name": "sample",
                     "lat": 37.5, "lng": 126.9, "competitor_count": 4,
                     "store_points": [{"lat": 37.5, "lng": 126.9}, {"lat": 37.51, "lng": 126.9}]}
        self.candidate = candidate
        self.lookup = Mock()
        self.lookup.invoke.return_value = {"ok": True, "source": "example", "data": {"candidates": [candidate]}}
        self.stations = Mock()
        self.stations.invoke.return_value = {"ok": True, "data": {"places": [
            {"place_id": "sample", "name": "Sample Station", "address": "Sample District",
             "lat": 37.5, "lng": 126.9},
        ]}}
        self.stats = Mock()
        self.stats.invoke.return_value = {"ok": True, "data": {"metrics": []}}
        self.enterContext(patch("backend.agent.graph.build_registry", return_value={
            "search_candidates": self.lookup, "search_nearby": self.stations, "get_market_stats": self.stats,
        }))

    def chat(self, **data):
        response = self.client.post("/api/chat", json={"message": "request", **data})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_archived_sample_evidence_survives_report_save(self):
        response = self.client.post("/api/chat/sample")
        self.assertEqual(response.status_code, 200, response.text)
        sample = response.json()
        candidate, = sample["candidates"]
        evidence = candidate["evidence"]["historical_market"]
        self.assertEqual(candidate["competitor_count"], 95)
        self.assertEqual(evidence["pdf"]["page"], 6)
        self.assertIn("유동인구 121,031", evidence["pdf"]["excerpt"])
        self.assertEqual(evidence["stores"]["count"], 2106)
        self.assertEqual(evidence["stores"]["radius_m"], 1000)
        self.analyze.assert_not_called()

        saved = self.client.post("/api/reports", json={
            "run_id": sample["run_id"], "title": "수성못 답사",
            "visit": {"candidate_id": candidate["candidate_id"], "date": "2026-12-04"},
        })
        self.assertEqual(saved.status_code, 201, saved.text)
        report_id = saved.json()["report"]["report_id"]
        detail = self.client.get("/api/reports/" + report_id)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["analysis"]["candidates"][0]["evidence"]["historical_market"], evidence)

    def test_other_candidate_does_not_inherit_suseongmot_evidence(self):
        candidate, = self.chat()["candidates"]
        self.assertEqual(candidate["evidence"]["historical_market"], {"status": "outside_coverage"})

    def test_live_chat_attaches_evidence_to_matching_landmark(self):
        self.analyze.return_value = RequestIntent(intent="recommend", landmark="수성못", industry="카페")
        self.regions.return_value = {}
        with patch("backend.agent.graph.resolve_place", return_value=PlaceAnchor(
            "27260", "대구 수성구", 35.828, 128.617, "수성못",
        )):
            candidate, = self.chat()["candidates"]
        self.assertEqual(candidate["name"], "수성못")
        self.assertEqual(candidate["evidence"]["historical_market"]["pdf"]["page"], 6)

    def test_chat_follow_up_rent_check_and_persistent_logs(self):
        first = self.chat()
        self.assertTrue(first["message"].startswith("우선 답사 후보"))
        self.assertEqual(first["candidates"][0]["outcome"], "needs_verification")
        self.assertEqual(first["candidates"][0]["competitor_count"], 1)
        self.assertEqual(first["candidates"][0]["search_radius_m"], 500)
        self.assertIn(1500, [call.args[0]["radius_m"] for call in self.stations.invoke.call_args_list])
        self.analyze.return_value = RequestIntent(intent="recommend", max_monthly_rent_krw=1800000)
        second = self.chat(session_id=first["session_id"], rent_inputs=[{
            "candidate_id": self.candidate["candidate_id"], "listing_reference": "sample", "monthly_rent_krw": 1700000,
            "checked_on": "2026-11-18",
        }])
        self.assertEqual(second["conditions"]["region"], "region")
        self.assertEqual(second["conditions"]["max_station_distance_m"], 500)
        self.assertEqual(second["conditions"]["max_monthly_rent_krw"], 1800000)
        self.assertTrue(second["candidates"][0]["recommended"])
        self.assertTrue(second["message"].startswith("1순위 상권"))
        path = "/api/logs/" + first["session_id"]
        events = self.client.get(path).json()["events"]
        self.assertEqual(events, first["events"] + second["events"])
        self.assertEqual(self.client.get("/api/logs").json()["total"], 1)
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.get(path).status_code, 404)

    @patch("backend.agent.graph.ChatOpenAI")
    def test_model_choice_leads_reply_and_candidate_order(self, model):
        places = self.stations.invoke.return_value["data"]["places"]
        places[0]["name"] = "뚝섬역 2호선"
        places.append({**places[0], "place_id": "second", "name": "성수역 2호선"})
        select = model.return_value.bind.return_value.invoke
        select.return_value.content = '{"index": 1}'
        result = self.chat()
        self.assertEqual(result["candidates"][0]["candidate_id"], "station:second")
        self.assertTrue(result["message"].startswith("우선 답사 후보로 성수역 2호선 인근을 추천드려요."))
        self.assertIn("비교한 후보는 뚝섬역 2호선 · 성수역 2호선입니다.", result["message"])
        self.assertIn("개별 매물 월세", result["message"])
        self.assertEqual(len(result["candidates"]), 2)
        select.assert_called_once()

        select.return_value.content = '{"index": 99}'
        fallback = self.chat()
        self.assertEqual(fallback["candidates"][0]["candidate_id"], "station:sample")

    def test_chat_changes_only_station_distance_from_follow_up(self):
        first = self.chat()
        result = self.chat(
            session_id=first["session_id"],
            message="\uc5ed \uac70\ub9ac\ub9cc 300m\ub85c \ubc14\uafd4\uc918",
        )
        self.assertEqual(
            result["conditions"], {**first["conditions"], "max_station_distance_m": 300},
        )
        self.analyze.assert_called_once()

    def test_store_api_failure_is_reported_as_lookup_failure(self):
        self.lookup.invoke.return_value = {"ok": False, "error": {"code": "UPSTREAM_ERROR"}}
        result = self.chat()
        self.assertEqual(result["status"], "partial")
        self.assertIn("조회에 실패", result["message"])
        self.assertNotIn("집계했어요", result["message"])
        self.assertEqual(result["candidates"], [])

    def test_reference_date_is_planned_forwarded_and_explained(self):
        self.analyze.return_value = RequestIntent(
            intent="recommend", region="region", industry="industry",
            reference_date=date(2099, 1, 1), visit_date=date(2026, 11, 21),
            prefer_fewer_competitors=True,
        )
        self.lookup.invoke.return_value["data"]["actual_reference_period"] = "202611"
        result = self.chat()
        self.assertEqual(result["conditions"]["visit_date"], "2026-11-21")
        self.assertTrue(result["conditions"]["prefer_fewer_competitors"])
        self.assertIn("2099-01-01", result["message"])
        self.assertIn("202611", result["message"])
        self.assertEqual(self.lookup.invoke.call_args.args[0]["reference_date"], "2099-01-01")
        self.assertEqual(self.stats.invoke.call_args.args[0]["reference_date"], "2099-01-01")
        plan = next(event["payload"]["steps"] for event in result["events"] if event["type"] == "plan_created")
        self.assertEqual(plan["get_market_stats"]["after"], ["search_candidates"])
        self.assertIn("lat", plan["search_nearby"]["from_result"])

    def test_replans_at_most_three_times_and_keeps_conditions(self):
        self.analyze.return_value = RequestIntent(
            intent="recommend", region="region", industry="industry",
            max_station_distance_m=500, allow_adjacent=True,
        )
        self.stations.invoke.return_value = {"ok": True, "data": {"places": [], "has_more": False}}
        result = self.chat()
        self.assertEqual(self.lookup.invoke.call_count, 4)
        self.assertEqual(len(result["replan"]), 3)
        self.assertEqual([step["region_code"] for step in result["replan"]], ["11410", "11560", "11380"])
        self.assertEqual(result["replan"][-1]["stop_reason"], "limit_reached")
        self.assertFalse(any(item["recommended"] for item in result["candidates"]))
        self.assertNotIn("우선 답사 후보", result["message"])

    def test_report_crud_conflicts_and_validation(self):
        chat = self.chat()
        payload = {"run_id": chat["run_id"], "title": "visit", "visit": {
            "candidate_id": self.candidate["candidate_id"], "date": "2026-11-18",
            "start_time": "14:00", "end_time": "15:00",
        }}
        first = self.client.post("/api/reports", json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        report_id = first.json()["report"]["report_id"]
        path = "/api/reports/" + report_id
        payload["visit"].update(start_time="14:30", end_time="15:30")
        second = self.client.post("/api/reports", json=payload)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["conflicts"][0]["report_id"], report_id)
        self.assertEqual(self.client.get("/api/reports").json()["total"], 2)
        self.assertEqual(self.client.get(path).json()["analysis"]["conditions"]["region"], "region")
        self.assertEqual(self.client.patch(path, json={"title": None}).status_code, 422)
        self.assertEqual(self.client.patch(path, json={"memo": "new"}).json()["report"]["memo"], "new")
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_report_saves_independent_listing_photos_without_visit_times(self):
        chat = self.chat()
        photo = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII=")
        payload = {
            "run_id": chat["run_id"], "title": "Visit",
            "visit": {"candidate_id": self.candidate["candidate_id"], "date": "2026-11-19"},
            "visit_status": "in_progress",
            "listings": [
                {"title": "Listing 1", "notes": "Check ventilation", "photos": [photo]},
                {"title": "Listing 2", "notes": "Near main road", "photos": []},
            ],
        }
        response = self.client.post("/api/reports", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        saved = response.json()["report"]
        self.assertIsNone(saved["visit"]["start_time"])
        self.assertEqual(saved["visit_status"], "in_progress")
        path = "/api/reports/" + saved["report_id"]
        updated = self.client.patch(path, json={"visit_status": "completed"}).json()["report"]
        self.assertEqual(updated["visit_status"], "completed")
        self.assertEqual(updated["listings"][0]["photos"], [photo])
        self.assertEqual(updated["listings"][1]["notes"], "Near main road")
        self.assertNotIn("listings", self.client.get("/api/reports").json()["items"][0])
        invalid = self.client.patch(path, json={"listings": [
            {"title": "Bad listing", "photos": ["data:image/svg+xml;base64,PHN2Zz4="]},
        ]})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(self.client.get(path).json()["listings"], updated["listings"])

    @patch("backend.api.chat.save_events", side_effect=sqlite3.OperationalError)
    def test_log_storage_failure_does_not_block_chat(self, _save):
        result = self.chat()
        self.assertIn("LOG_STORAGE_UNAVAILABLE", result["warnings"])
        self.assertTrue(result["events"])

    def test_invalid_payload_does_not_echo_input(self):
        response = self.client.post("/api/chat", json={"message": "ok", "private_value": "example-secret"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("example-secret", response.text)

    def test_constraints_at_boundary_and_missing_rent(self):
        intent = RequestIntent(intent="recommend", max_station_distance_m=500, max_monthly_rent_krw=2000000)
        station = self.stations.invoke.return_value
        rent = RentInput(candidate_id="id", listing_reference="sample", monthly_rent_krw=2000000, checked_on=date(2026, 11, 18))
        with patch("backend.agent.constraints._distance_m", return_value=500):
            checks, status = evaluate_candidate(self.candidate, station, intent, rent)
            self.assertEqual(checks["station_distance_m"]["status"], "met")
            self.assertEqual(status, "met")
            self.assertEqual(evaluate_candidate(self.candidate, station, intent, None)[1], "needs_verification")

    def test_requested_facility_and_openapi_contract(self):
        self.analyze.return_value = RequestIntent(
            intent="recommend", region="region", industry="industry", facility_categories=["CS2"],
        )
        result = self.chat()
        self.assertIn("CS2", result["candidates"][0]["evidence"]["nearby_facilities"])
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertEqual(set(paths["/api/reports/{report_id}"]), {"get", "patch", "delete"})
        self.assertNotIn("patch", paths["/api/logs/{session_id}"])

    def test_place_search_limits_stations_to_the_anchor_area(self):
        self.regions.return_value = {}
        self.stations.invoke.return_value["data"]["places"].append(
            {"place_id": "far", "name": "Far Station", "address": "Sample District",
             "lat": 37.52, "lng": 126.9},
        )
        with patch("backend.agent.graph.resolve_place", return_value=PlaceAnchor("11440", "Sample District", 37.5, 126.9)):
            result = self.chat()
        self.assertEqual([row["candidate_id"] for row in result["candidates"]], ["station:sample"])
        self.assertIn(1000, [call.args[0]["radius_m"] for call in self.stations.invoke.call_args_list])

    def test_short_souvenir_shop_reply_keeps_landmark_and_radius(self):
        with (
            patch("backend.agent.graph.resolve_place", return_value=PlaceAnchor("11440", "Sample District", 37.5, 126.9)),
            patch("backend.agent.graph.resolve_industry", side_effect=[{}, {"G21306": "장난감 소매업"}]) as industry,
        ):
            first = self.chat(message="스파크랜드 인근 200미터 이내에서 애니메이션 굿즈샵 하고싶어")
            second = self.chat(session_id=first["session_id"], message="애니메이션 굿즈 소품샵 할려고")
            third = self.chat(session_id=first["session_id"], message="애니메이션 굿즈 소품샵 하고싶어 .")
        self.assertEqual(first["status"], "needs_input")
        self.assertEqual(second["status"], "completed")
        self.assertEqual(second["conditions"], {**first["conditions"], "industry": "애니메이션 굿즈 소품샵"})
        self.assertEqual(second["conditions"]["max_landmark_distance_m"], 200)
        self.assertIn("G21306", second["message"])
        self.assertIn("G21306", third["message"])
        self.assertEqual(industry.call_count, 2)
        self.analyze.assert_not_called()

    def test_landmark_radius_follow_up_reuses_selected_industry(self):
        self.candidate["store_points"].append({"lat": 37.50135, "lng": 126.9})
        with (
            patch("backend.agent.graph.resolve_place", return_value=PlaceAnchor("11440", "Sample District", 37.5, 126.9)),
            patch("backend.agent.graph.resolve_industry", return_value={"G21302": "문구/회화용품 소매업"}) as industry,
        ):
            first = self.chat(message="대구 스파크랜드 인근 100미터 이내에서 소품샵을 하고싶어.")
            second = self.chat(session_id=first["session_id"], message="인근 200미터 이내에서는 ?")
            third = self.chat(session_id=first["session_id"], message="거리 100미터로 바꿔줘")
        self.assertEqual(second["conditions"], {**first["conditions"], "max_landmark_distance_m": 200})
        self.assertEqual(third["conditions"], first["conditions"])
        self.assertEqual(first["candidates"][0]["competitor_count"], 1)
        self.assertEqual(second["candidates"][0]["competitor_count"], 2)
        self.assertIn("G21302", second["message"])
        industry.assert_called_once()
        self.analyze.assert_not_called()

    def test_landmark_address_reply_keeps_radius_and_industry(self):
        with patch("backend.agent.graph.resolve_place", return_value=None) as place:
            first = self.chat(message="대구 스파크랜드 인근 50미터 이내에서 소품샵을 하고싶어.")
            second = self.chat(session_id=first["session_id"], message="대구 중구 스파크랜드")
        self.assertEqual(first["status"], "needs_input")
        self.assertEqual(second["conditions"]["landmark"], "대구 중구 스파크랜드")
        self.assertEqual(second["conditions"]["max_landmark_distance_m"], 50)
        self.assertEqual(second["conditions"]["industry"], "소품샵")
        self.assertEqual(place.call_args.args[0], "대구 중구 스파크랜드")
        self.analyze.assert_not_called()

    def test_landmark_can_be_the_reference_without_an_administrative_name(self):
        self.analyze.return_value = RequestIntent(
            intent="recommend", landmark="Sample Park", industry="industry",
            max_landmark_distance_m=100,
        )
        with patch("backend.agent.graph.resolve_place", return_value=PlaceAnchor(
            "11440", "Sample District", 37.5, 126.9,
        )):
            result = self.chat()
        self.regions.assert_not_called()
        candidate, = result["candidates"]
        self.assertEqual((candidate["name"], candidate["lat"]), ("Sample Park", 37.5))
        self.assertEqual(candidate["search_radius_m"], 100)
        self.assertEqual(candidate["competitor_count"], 1)
        self.assertEqual(candidate["count_scope"], "landmark_radius_in_searched_region")
