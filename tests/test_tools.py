"""Regression checks for the public store listing adapter."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import requests

from backend.config import Settings
from backend.tools.registry import build_registry


def response(items, total, code="00", status=200):
    return Mock(status_code=status, json=Mock(return_value={
        "header": {"resultCode": code},
        "body": {"totalCount": total, "items": items},
    }))


def store(identifier, latitude):
    return {
        "bizesId": identifier, "adongCd": "11440555", "adongNm": "Sample",
        "signguCd": "11440", "ctprvnNm": "Seoul", "signguNm": "Mapo-gu",
        "lat": latitude, "lon": 126.9,
    }


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.tool = build_registry()["search_candidates"]
        self.settings = Settings(Path("unused"), store_api_key="example")
        self.query = {"region_code": "11440", "industry_code": "I21201"}

    @patch("backend.tools.candidates.requests.get")
    def test_aggregates_all_pages(self, get):
        get.side_effect = [response([store("a", 37.5)], 2), response([store("b", 37.6)], 2)]
        result = self.tool.invoke(self.query, self.settings)
        candidate, = result["data"]["candidates"]
        self.assertEqual(candidate["competitor_count"], 2)
        self.assertEqual(candidate["district_name"], "Seoul Mapo-gu")
        self.assertAlmostEqual(candidate["lat"], 37.55)
        self.assertEqual(get.call_args.kwargs["params"]["pageNo"], 2)
        self.assertEqual(get.call_args.kwargs["params"]["numOfRows"], 300)

    @patch("backend.tools.candidates.requests.get")
    def test_empty_result_is_success(self, get):
        get.return_value = response([], 0)
        self.assertEqual(self.tool.invoke(self.query, self.settings)["data"]["candidates"], [])

    @patch("backend.tools.candidates.requests.get")
    def test_provider_limit_and_failure_codes(self, get):
        for code, expected in [("22", "RATE_LIMITED"), ("30", "UPSTREAM_ERROR")]:
            with self.subTest(code=code):
                get.return_value = response([], 0, code=code)
                self.assertEqual(self.tool.invoke(self.query, self.settings)["error"]["code"], expected)

    @patch("backend.tools.candidates.requests.get", side_effect=requests.Timeout)
    def test_timeout(self, _get):
        self.assertEqual(self.tool.invoke(self.query, self.settings)["error"]["code"], "TIMEOUT")

    def test_invalid_input_and_missing_key(self):
        self.assertEqual(self.tool.invoke({}, self.settings)["error"]["code"], "INVALID_INPUT")
        result = self.tool.invoke(self.query, Settings(Path("unused")))
        self.assertEqual(result["error"]["code"], "MISSING_API_KEY")


class BusStopTests(unittest.TestCase):
    @patch("backend.tools.bus_stops.requests.get")
    def test_counts_provider_total_and_does_not_treat_errors_as_zero(self, get):
        tool = build_registry()["count_bus_stops"]
        query = {"lat": 36.32, "lng": 127.42}
        settings = Settings(Path("unused"), tago_api_key="example")
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "response": {"header": {"resultCode": "00"}, "body": {"totalCount": 14}},
        }))
        self.assertEqual(tool.invoke(query, settings)["data"], {"count": 14, "radius_m": 500})
        get.return_value.status_code = 403
        self.assertFalse(tool.invoke(query, settings)["ok"])
        self.assertEqual(tool.invoke(query, Settings(Path("unused")))["error"]["code"], "MISSING_API_KEY")


class NearbyTests(unittest.TestCase):
    def setUp(self):
        self.tool = build_registry()["search_nearby"]
        self.settings = Settings(Path("unused"), kakao_rest_api_key="example")
        self.query = {"lat": 37.55, "lng": 126.9, "category": "SW8", "radius_m": 500}

    @patch("backend.tools.nearby.requests.get")
    def test_maps_places_and_reports_more_results(self, get):
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "meta": {"total_count": 18, "is_end": False},
            "documents": [{
                "id": "1", "place_name": "Sample station", "address_name": "Sample address",
                "road_address_name": "", "x": "126.9", "y": "37.55",
                "place_url": "https://place.map.kakao.com/1", "distance": "120",
            }],
        }))
        data = self.tool.invoke(self.query, self.settings)["data"]
        self.assertTrue(data["has_more"])
        self.assertEqual(data["places"][0]["distance_m"], 120)
        self.assertEqual(data["places"][0]["address"], "Sample address")
        self.assertEqual(get.call_args.kwargs["params"]["x"], 126.9)
        self.assertEqual(get.call_args.kwargs["params"]["sort"], "distance")

    @patch("backend.tools.nearby.requests.get")
    def test_distinguishes_empty_response_from_provider_errors(self, get):
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "meta": {"total_count": 0, "is_end": True}, "documents": [],
        }))
        self.assertEqual(self.tool.invoke(self.query, self.settings)["data"]["places"], [])
        get.return_value = Mock(status_code=200, json=Mock(return_value={"message": "error"}))
        self.assertEqual(self.tool.invoke(self.query, self.settings)["error"]["code"], "UPSTREAM_ERROR")
        get.return_value = Mock(status_code=429)
        self.assertEqual(self.tool.invoke(self.query, self.settings)["error"]["code"], "RATE_LIMITED")

    @patch("backend.tools.nearby.requests.get", side_effect=requests.Timeout)
    def test_timeout_and_input_validation(self, get):
        invalid = {**self.query, "radius_m": 20001}
        self.assertEqual(self.tool.invoke(invalid, self.settings)["error"]["code"], "INVALID_INPUT")
        self.assertEqual(
            self.tool.invoke(self.query, Settings(Path("unused")))["error"]["code"],
            "MISSING_API_KEY",
        )
        get.assert_not_called()
        self.assertEqual(self.tool.invoke(self.query, self.settings)["error"]["code"], "TIMEOUT")


class MarketStatsTests(unittest.TestCase):
    def setUp(self):
        self.tool = build_registry()["get_market_stats"]
        self.settings = Settings(Path("unused"), reb_api_key="example")

    @patch("backend.tools.market_stats.requests.get")
    def test_maps_district_to_province_and_selects_reference_quarter(self, get):
        def reply(_url, params, **_kwargs):
            rows = [
                {
                    "STATBL_ID": params["STATBL_ID"], "CLS_ID": 500002, "ITM_ID": 100001,
                    "WRTTIME_IDTFR_ID": period, "DTA_VAL": value, "UI_NM": "%",
                }
                for period, value in [("202602", 7), ("202601", 0)]
            ]
            return Mock(status_code=200, json=Mock(return_value={"SttsApiTblData": [
                {"head": [{"list_total_count": 2}, {"RESULT": {"CODE": "INFO-000"}}]},
                {"row": rows},
            ]}))

        get.side_effect = reply
        result = self.tool.invoke(
            {"region_code": "11440", "reference_date": "2026-03-31"}, self.settings,
        )
        for metric in result["data"]["metrics"]:
            self.assertEqual(metric["period"], "202601")
            self.assertEqual(metric["value"], 0)
            self.assertEqual(metric["region_code"], "11")
        self.assertEqual(get.call_args.kwargs["params"]["CLS_ID"], 500002)

    @patch("backend.tools.market_stats.requests.get")
    def test_requested_land_price_is_monthly_national_reference(self, get):
        empty = Mock(status_code=200, json=Mock(return_value={"RESULT": {"CODE": "INFO-200"}}))
        monthly = Mock(status_code=200, json=Mock(return_value={"SttsApiTblData": [
            {"head": [{"list_total_count": 1}, {"RESULT": {"CODE": "INFO-000"}}]},
            {"row": [{"STATBL_ID": "A_2024_00903", "CLS_ID": 500001, "ITM_ID": 100001,
                      "WRTTIME_IDTFR_ID": "202610", "DTA_VAL": 0.2, "UI_NM": "%"}]},
        ]}))
        get.side_effect = [empty, empty, monthly]
        result = self.tool.invoke({"region_code": "11", "include_land_price": True}, self.settings)
        indicator = result["data"]["land_price_change"]
        self.assertEqual((indicator["value"], indicator["period"], indicator["region_scope"]), (0.2, "202610", "national"))
        self.assertEqual(get.call_args.kwargs["params"]["DTACYCLE_CD"], "MM")

    @patch("backend.tools.market_stats.requests.get")
    def test_treats_no_data_as_missing_and_provider_errors_as_failures(self, get):
        query = {"region_code": "11"}
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "RESULT": {"CODE": "INFO-200"},
        }))
        self.assertTrue(all(row["value"] is None for row in self.tool.invoke(
            query, self.settings,
        )["data"]["metrics"]))
        get.return_value = Mock(status_code=200, json=Mock(return_value={
            "RESULT": {"CODE": "ERROR-290"},
        }))
        self.assertEqual(self.tool.invoke(query, self.settings)["error"]["code"], "UPSTREAM_ERROR")
        get.return_value = Mock(status_code=429)
        self.assertEqual(self.tool.invoke(query, self.settings)["error"]["code"], "RATE_LIMITED")
