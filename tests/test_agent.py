"""Verify the recommendation graph and resolution guardrails."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from backend.agent.graph import build_agent
from backend.agent.resolution import resolve_region
from backend.agent.state import RequestIntent
from backend.config import Settings


class GraphTests(unittest.TestCase):
    def test_accessibility_counts_station_names_once_and_keeps_nearest_distance(self):
        from backend.agent.graph import _accessibility

        candidate = {"lat": 37.5, "lng": 126.9}
        rail = {"ok": True, "data": {"places": [
            {"name": "중앙로역 1호선", "lat": 37.501, "lng": 126.9},
            {"name": "중앙로역 2호선", "lat": 37.502, "lng": 126.9},
            {"name": "다른역 1호선", "lat": 37.503, "lng": 126.9},
        ]}}
        bus = {"ok": True, "data": {"count": 6}}
        access = _accessibility(candidate, rail, bus)
        self.assertEqual(access["station_names"], ["중앙로역", "다른역"])
        self.assertEqual(access["station_count"], 2)
        self.assertEqual(access["nearest_station"], {"name": "중앙로역", "distance_m": 111})
        self.assertEqual(access["bus_stop_count"], 6)
        self.assertIsNone(_accessibility(candidate, rail, None)["bus_stop_count"])

    @patch("backend.agent.resolution.requests.get")
    def test_souvenir_shop_alias_uses_provider_category(self, get):
        from backend.agent.resolution import resolve_industry

        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "header": {"resultCode": "00"},
            "body": {"items": [{
                "indsLclsNm": "소매업", "indsLclsCd": "G2",
                "indsMclsNm": "장식품 소매", "indsMclsCd": "G218",
                "indsSclsNm": "기념품점", "indsSclsCd": "G21802",
            }, {
                "indsLclsNm": "소매업", "indsLclsCd": "G2",
                "indsMclsNm": "문화용품 소매", "indsMclsCd": "G213",
                "indsSclsNm": "문구/회화용품 소매업", "indsSclsCd": "G21302",
            }]},
        }))
        for name in ("소품샵", "소품숍"):
            with self.subTest(name=name):
                self.assertEqual(resolve_industry(name, self.settings), {"G218": "장식품 소매"})
        self.assertEqual(resolve_industry("기념품점", self.settings), {"G21802": "기념품점"})
        choose_code = Mock(return_value="G21302")
        self.assertEqual(
            resolve_industry("소품샵", self.settings, choose_code), {"G21302": "문구/회화용품 소매업"},
        )
        self.assertIn("G21302", choose_code.call_args.args[0])
        choose_code.return_value = "G99999"
        self.assertEqual(resolve_industry("소품샵", self.settings, choose_code), {"G218": "장식품 소매"})
        choose_code.return_value = None
        self.assertEqual(resolve_industry("애니메이션 굿즈 소품샵", self.settings, choose_code), {"G218": "장식품 소매"})
        self.assertEqual(resolve_industry("애니메이션 굿즈샵", self.settings, choose_code), {"G218": "장식품 소매"})
        choose_code.reset_mock()
        self.assertEqual(resolve_industry("기념품점", self.settings, choose_code), {"G21802": "기념품점"})
        choose_code.assert_not_called()

    def test_landmark_radius_and_industry_from_colloquial_request(self):
        from backend.agent.graph import _simple_location_request

        intent = _simple_location_request("대구 스파크랜드 인근 50미터 이내에서 소품샵을 하고싶어.")
        self.assertEqual(intent.landmark, "대구 스파크랜드")
        self.assertEqual(intent.max_landmark_distance_m, 50)
        self.assertEqual(intent.industry, "소품샵")
        self.assertIsNone(intent.max_station_distance_m)

    def test_colloquial_location_request_preserves_place_and_added_conditions(self):
        from backend.agent.graph import _simple_location_request

        text = ("\ub300\uad6c \ub3d9\uc131\ub85c\uc5d0\uc11c \uce74\ud398\ub97c \ud560\uac70\uc57c. "
                "\uc9c0\ud558\ucca0\uc5ed\uc5d0\uc11c 100m \uc774\ub0b4\ub85c \ucc3e\uc544\uc8fc\uc138\uc694. "
                "\uc6d4\uc138 200\ub9cc \uc6d0 \uc774\ud558\ub85c \ucc3e\uc544\uc8fc\uc138\uc694.")
        intent = _simple_location_request(text)
        self.assertIsNotNone(intent)
        self.assertEqual(intent.region, "\ub300\uad6c \ub3d9\uc131\ub85c")
        self.assertEqual(intent.max_station_distance_m, 100)
        self.assertEqual(intent.max_monthly_rent_krw, 2_000_000)

    def test_analysis_accepts_null_clear_conditions_from_model(self):
        intent = RequestIntent.model_validate({"intent": "help", "clear_conditions": None})
        self.assertEqual(intent.clear_conditions, [])

    @patch("backend.agent.graph.resolve_region", return_value={})
    @patch("backend.agent.graph.resolve_place", return_value=None)
    @patch("backend.agent.graph.resolve_industry", return_value={"I21201": "cafe"})
    @patch("backend.agent.graph._analyze")
    def test_complete_request_skips_llm_and_does_not_inherit_old_rent(self, analyze, industry, place, region):
        message = ("\ub3d9\uc131\ub85c\uc5d0\uc11c \uce74\ud398\ub97c \uc5f4\uace0 \uc2f6\uc5b4\uc694. "
                   "\uc9c0\ud558\ucca0\uc5ed\uc5d0\uc11c 200m \uc774\ub0b4\ub85c \ucc3e\uc544\uc8fc\uc138\uc694.")
        result = build_agent(self.settings).invoke({
            "message": message,
            "previous_intent": RequestIntent(intent="recommend", max_monthly_rent_krw=100),
        })
        self.assertEqual(result["intent"].max_station_distance_m, 200)
        self.assertIsNone(result["intent"].max_monthly_rent_krw)
        analyze.assert_not_called()

    def setUp(self):
        self.settings = Settings(
            Path("unused"), store_api_key="store", kakao_rest_api_key="map",
            gms_api_key="llm", gms_base_url="https://example.com", gms_model="test",
        )

    @patch("backend.agent.graph.resolve_region")
    @patch("backend.agent.graph._analyze")
    def test_missing_condition_stops_before_provider_lookup(self, analyze, region):
        analyze.return_value = RequestIntent(intent="recommend", industry="retail")
        self.assertEqual(build_agent(self.settings).invoke({"message": "test"})["status"], "needs_input")
        region.assert_not_called()

    @patch("backend.agent.graph.build_registry")
    @patch("backend.agent.graph.resolve_industry", return_value={"I21201": "retail"})
    @patch("backend.agent.graph.resolve_region", return_value={"11440": "one", "26350": "two"})
    @patch("backend.agent.graph._analyze")
    def test_ambiguous_region_stops_before_candidate_tools(self, analyze, region, industry, registry):
        analyze.return_value = RequestIntent(intent="recommend", region="area", industry="retail")
        tool = Mock()
        registry.return_value = {"search_candidates": tool}
        self.assertEqual(build_agent(self.settings).invoke({"message": "test"})["status"], "needs_input")
        tool.invoke.assert_not_called()

    @patch("backend.agent.graph.build_registry")
    @patch("backend.agent.graph.resolve_industry", return_value={"I21201": "retail"})
    @patch("backend.agent.graph.resolve_region", return_value={"11440": "area"})
    @patch("backend.agent.graph._analyze")
    def test_reports_station_lookup_failure_without_station_area(self, analyze, region, industry, registry):
        analyze.return_value = RequestIntent(
            intent="recommend", region="area", industry="retail",
            max_station_distance_m=500, max_monthly_rent_krw=2000000,
        )
        candidates = [{"district_code": "11440", "lat": 37.5, "lng": 126.9}] * 2
        candidate_tool = Mock()
        candidate_tool.invoke.return_value = {
            "ok": True, "source": "store", "data": {"candidates": candidates},
        }
        stats = Mock()
        stats.invoke.return_value = {"ok": True, "data": {}}
        station = Mock()
        station.invoke.return_value = {"ok": False, "error": {"code": "TIMEOUT"}}
        registry.return_value = {
            "search_candidates": candidate_tool, "get_market_stats": stats, "search_nearby": station,
        }
        result = build_agent(self.settings).invoke({"message": "test"})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["lookup_results"], [])
        self.assertIn("TIMEOUT", result["warnings"])
        stats.invoke.assert_not_called()
        self.assertEqual(station.invoke.call_args.args[0]["radius_m"], 1500)

    @patch("backend.agent.resolution.requests.get")
    def test_region_uses_provider_district_code(self, get):
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "meta": {"is_end": True},
            "documents": [{
                "address_type": "REGION", "address_name": "Province District",
                "address": {"h_code": "1144000000", "region_2depth_name": "District",
                            "region_3depth_name": ""},
            }],
        }))
        self.assertEqual(resolve_region("District", self.settings), {"11440": "Province District"})

    @patch("backend.agent.resolution.requests.get")
    def test_place_anchor_uses_kakao_coordinates_and_district(self, get):
        from backend.agent.resolution import resolve_place
        get.side_effect = [
            Mock(status_code=200, json=Mock(return_value={
                "meta": {"is_end": True}, "documents": [{
                    "place_name": "\uc911\uc559\ub85c\uc5ed \ub300\uad6c1\ud638\uc120",
                    "category_group_code": "SW8", "address_name": "\ub300\uad6c \uc911\uad6c \uc0d8\ud50c",
                    "x": "128.59", "y": "35.87",
                }],
            })),
            Mock(status_code=200, json=Mock(return_value={"documents": [{
                "region_type": "B", "code": "2711012300",
                "region_1depth_name": "\ub300\uad6c", "region_2depth_name": "\uc911\uad6c",
            }]})),
        ]
        anchor = resolve_place("\ub3d9\uc131\ub85c", self.settings)
        self.assertEqual((anchor.region_code, anchor.lat, anchor.lng), ("27110", 35.87, 128.59))

    @patch("backend.agent.resolution.requests.get")
    def test_place_search_uses_unique_main_branch_within_requested_city(self, get):
        from backend.agent.resolution import resolve_place

        main = {"place_name": "성심당 본점", "address_name": "대전 중구 은행동", "x": "127.43", "y": "36.33"}
        get.side_effect = [
            Mock(status_code=200, json=Mock(return_value={
                "meta": {"is_end": True},
                "documents": [main, {**main, "place_name": "성심당 대전역점", "x": "127.44"},
                              {**main, "address_name": "대구 중구 샘플", "x": "128.59"}],
            })),
            Mock(status_code=200, json=Mock(return_value={"documents": [{
                "region_type": "B", "code": "3014010500",
                "region_1depth_name": "대전", "region_2depth_name": "중구",
            }]})),
        ]
        anchor = resolve_place("대전 성심당", self.settings)
        self.assertEqual((anchor.region_code, anchor.place_name, anchor.lng), ("30140", "성심당 본점", 127.43))

    @patch("backend.agent.resolution.requests.get")
    def test_place_search_matches_name_and_address_prefix_separately(self, get):
        from backend.agent.resolution import resolve_place

        place = {"place_name": "스파크랜드", "address_name": "대구 중구 공평동", "x": "128.59", "y": "35.87"}
        get.side_effect = [
            Mock(status_code=200, json=Mock(return_value={
                "meta": {"is_end": True},
                "documents": [place, {**place, "address_name": "대구 동구 샘플", "x": "128.65"}],
            })),
            Mock(status_code=200, json=Mock(return_value={"documents": [{
                "region_type": "B", "code": "2711012300",
                "region_1depth_name": "대구", "region_2depth_name": "중구",
            }]})),
        ]
        anchor = resolve_place("대구 중구 스파크랜드", self.settings)
        self.assertEqual((anchor.region_code, anchor.lng), ("27110", 128.59))
