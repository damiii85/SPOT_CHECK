# SPOT CHECK 프로젝트 구조

| 경로 | 역할 |
| --- | --- |
| `backend/main.py` | FastAPI 진입점, 정적 화면 제공, SQLite 초기화 |
| `backend/api/chat.py` | 입지 분석, 수성못 예시, 분석 결과 저장 |
| `backend/agent/`, `backend/tools/` | 사용자 조건 해석, 외부 자료 조회, 후보 비교 |
| `backend/market_evidence.py` | 대구 수성못 후보 식별, PDF 6쪽 발췌, CSV 집계 읽기 |
| `data/evidence/suseongmot/` | AI 프로젝트 2의 PDF와 원본 CSV에서 확인한 집계 |
| `backend/api/reports.py`, `backend/storage/` | 보고서와 분석 결과를 SQLite에 저장하고 조회 |
| `frontend/` | 분석 대화, 후보 지도, 상권 근거, 보고서 화면 |
| `tests/` | Agent, 외부 응답 처리, API 통합 검증 |
| `outputs/` | 기존 제출용 설계 문서와 검증 결과 |

분석 요청이 들어오면 Agent가 후보를 만들고, 챗 API가 수성못 후보에 보관 자료를 추가합니다. 분석 응답을 SQLite 실행 기록에 저장하며, 답사 보고서는 이 기록을 참조합니다. 예시 조회도 같은 저장 흐름을 사용합니다.
