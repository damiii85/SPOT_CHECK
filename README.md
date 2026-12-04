# SPOT CHECK

SPOT CHECK는 예비 창업자가 업종, 지역, 역·랜드마크와의 거리, 월세 예산을 채팅으로 입력하면 답사할 상권을 추천하는 서비스입니다. 동종 점포와 주변 시설, 지역 임대료·공실률을 비교해 우선 답사 후보와 추천 이유를 보여줍니다. 관심 후보는 지도에서 확인하고 답사 보고서로 저장할 수 있습니다.

## 수성못 분석과 근거 확인

이 프로젝트는 AI 프로젝트 3의 입지 분석 및 답사 보고서에 AI 프로젝트 2의 대구 수성못 상권 자료를 연결합니다. 분석 화면에서 **수성못 분석 예시 보기 → 후보 상세 → 상권 근거 보기 → 답사 보고서 저장** 순서로 확인할 수 있습니다. 예시 조회와 보고서 저장은 API 키 없이 동작합니다. 지도는 카카오 지도 JavaScript 키가 있어야 표시됩니다.

- 실제 분석 결과에 대구 수성구의 수성못 또는 수성못역 후보가 있으면, PDF 6쪽과 상가 CSV 집계를 표시합니다.
- PDF는 2026년 6~7월 기준 수성못 상권 경계를 사용합니다. CSV는 2026년 10월 21일에 별도 파일럿 중심점 반경 1km에서 수집한 자료이며, 중복을 제거한 상가 ID 기준 전체 2,106곳 중 카페 95곳입니다.
- PDF와 CSV 요약은 `data/evidence/suseongmot/`에 포함되어 있습니다. 원본 CSV는 AI 프로젝트 2의 제출 ZIP에 있는 `data/raw/spots/suseongmot/stores.csv`입니다.
- 답사 보고서를 열면 분석 시 함께 저장된 근거를 다시 볼 수 있습니다. 수성못 자료와 연결되지 않는 후보의 상세에서는 자료 범위를 안내합니다.

### 로컬 실행

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --port 8000
```

브라우저에서 [입지 분석 화면](http://127.0.0.1:8000/spotcheck/)을 열면 됩니다. 실시간 분석에 필요한 환경 변수는 `.env.example`과 아래 실행 안내에서 확인할 수 있습니다.

## 폴더 안내

| 폴더 | 역할 |
| --- | --- |
| [backend/](backend/) | FastAPI 서버, 입지 분석 Agent, 외부 API 연동, 실행 로그와 SQLite 저장 |
| [frontend/](frontend/) | 입지 분석 채팅, 카카오 지도, 답사 보고서 관리 화면 |
| [tests/](tests/) | Agent, 외부 API 응답 처리, 백엔드 API 자동 테스트 |
| [outputs/](outputs/) | 과제 제출용 요구사항 정의서, Agent 설계 문서, Tool 정의서, API 명세서, 실행 안내 |

## 실행 안내

설치와 API 키 설정은 [제출용 README](outputs/7.%20README.md)를 참고하세요. 로컬 서버를 실행하면 [입지 분석 화면](http://127.0.0.1:8000/spotcheck/)에 접속할 수 있습니다.
