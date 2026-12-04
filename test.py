
import os
import requests
from pathlib import Path
from dotenv import load_dotenv

# .env 불러오기
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

STORE_KEY = os.getenv("STORE_API_KEY")
REB_KEY = os.getenv("REB_API_KEY")
KAKAO_KEY = os.getenv("KAKAO_REST_API_KEY")
GMS_KEY = os.getenv("GMS_API_KEY")

GMS_BASE_URL = os.getenv("GMS_BASE_URL", "").rstrip("/")
GMS_MODEL = os.getenv("GMS_MODEL", "gpt-5-nano")


def check_key(name, key):
    if not key:
        print(f"[{name}] FAIL - .env에 키가 없습니다.")
        return False
    return True


def test_kakao():
    if not check_key("KAKAO", KAKAO_KEY):
        return False

    response = requests.get(
        "https://dapi.kakao.com/v2/local/search/keyword.json",
        headers={"Authorization": f"KakaoAK {KAKAO_KEY}"},
        params={"query": "대구 동성로 카페", "size": 3},
        timeout=15,
    )

    data = response.json()
    places = data.get("documents", [])

    success = response.ok and bool(places)
    print(f"[KAKAO] HTTP {response.status_code}")
    print("검색 결과:", [p["place_name"] for p in places])
    return success


def test_store():
    if not check_key("STORE", STORE_KEY):
        return False

    response = requests.get(
        "https://apis.data.go.kr/B553077/api/open/sdsc2/storeListInRadius",
        params={
            "servicekey": STORE_KEY,
            "radius": 500,
            "cx": 128.5960,
            "cy": 35.8690,
            "pageNo": 1,
            "numOfRows": 3,
            "type": "json",
        },
        timeout=20,
    )

    data = response.json()
    header = data.get("header", {})
    items = data.get("body", {}).get("items", [])

    success = (
        response.ok
        and header.get("resultCode") == "00"
        and bool(items)
    )

    print(f"[STORE] HTTP {response.status_code}")
    print("결과 코드:", header.get("resultCode"))
    print("상가 수(이번 응답):", len(items))
    print("데이터 기준:", header.get("stdrYm"))
    return success


def test_reb():
    if not check_key("REB", REB_KEY):
        return False

    response = requests.get(
        "https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do",
        params={
            "KEY": REB_KEY,
            "STATBL_ID": "A_2024_00903",
            "DTACYCLE_CD": "MM",
            "CLS_ID": "500001",
            "ITM_ID": "100001",
            "START_WRTTIME": "2024",
            "Type": "json",
            "pIndex": 1,
            "pSize": 10,
        },
        timeout=20,
    )

    data = response.json()
    blocks = data.get("SttsApiTblData", [])
    head = blocks[0].get("head", []) if blocks else []
    rows = blocks[1].get("row", []) if len(blocks) > 1 else []

    result = next(
        (entry["RESULT"] for entry in head if "RESULT" in entry),
        {},
    )

    success = (
        response.ok
        and result.get("CODE") == "INFO-000"
        and bool(rows)
    )

    print(f"[REB] HTTP {response.status_code}")
    print("결과 코드:", result.get("CODE"))
    print("통계 데이터 수:", len(rows))
    print("첫 번째 통계:", rows[0].get("DTA_VAL") if rows else None)
    return success


def test_gms():
    if not check_key("GMS", GMS_KEY):
        return False

    if not GMS_BASE_URL:
        print("[GMS] FAIL - GMS_BASE_URL이 없습니다.")
        return False

    response = requests.post(
        f"{GMS_BASE_URL}/chat/completions",
        headers={
            "Authorization": f"Bearer {GMS_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": GMS_MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": "안녕하세요. 한 문장으로 인사해주세요.",
                }
            ],
            "max_completion_tokens": 1000,
        },
        timeout=45,
    )

    data = response.json()
    choices = data.get("choices", [])
    answer = (
        choices[0].get("message", {}).get("content", "")
        if choices else ""
    )

    success = response.ok and bool(answer.strip())

    print(f"[GMS] HTTP {response.status_code}")
    print("모델:", data.get("model"))
    print("AI 답변:", answer or "(빈 응답)")
    if choices:
        print("종료 이유:", choices[0].get("finish_reason"))
    return success


if __name__ == "__main__":
    tests = {
        "카카오": test_kakao,
        "소상공인": test_store,
        "한국부동산원": test_reb,
        "GMS": test_gms,
    }

    results = {}

    for name, test in tests.items():
        print(f"\n{'=' * 45}")
        print(f"{name} API 테스트")
        print("=" * 45)

        try:
            results[name] = test()
        except requests.RequestException as e:
            results[name] = False
            print(f"[오류] 네트워크 요청 실패: {type(e).__name__}")
        except (ValueError, KeyError, TypeError) as e:
            results[name] = False
            print(f"[오류] 응답 처리 실패: {type(e).__name__}")

    print("\n========== 최종 결과 ==========")
    for name, success in results.items():
        print(f"{name}: {'PASS' if success else 'FAIL'}")

    print(f"\n성공: {sum(results.values())}/{len(results)}")
