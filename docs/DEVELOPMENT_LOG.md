# SPOT CHECK 개발 기록

## #002 · 2026-12-04 · 독립 프로젝트 사본 검증

- 서비스 코드, 수성못 근거 자료, 테스트와 문서를 `SPOT_CHECK`에 복사했습니다. 원본 Git 이력, 가상환경, 환경 변수 파일과 로컬 DB는 복사 대상에서 제외했습니다.
- 사본에서 `python -m unittest discover -s tests`로 46개 테스트가 통과했습니다.
- 사본의 실제 로컬 HTTP 서버에서 헬스 체크, 분석 화면, 수성못 예시, 보고서 생성·목록·상세를 확인했습니다. 재조회한 PDF·CSV 근거는 분석 응답과 일치했습니다.

## #001 · 2026-12-04 · 수성못 상권 자료 통합

- AI 프로젝트 3의 FastAPI와 답사 화면에 AI 프로젝트 2 제출 ZIP의 수성못 자료를 연결했습니다.
- PDF 6쪽의 상권 설명과 별도 CSV 반경 집계를 후보에 추가하며, 답사 보고서에서 당시 저장된 근거를 확인할 수 있습니다.
- 현재 검증 범위는 수성못 예시, 일치·불일치 후보의 자료 연결, 보고서 저장 및 재조회입니다.

| 변경 파일 | 내용 |
| --- | --- |
| `backend/api/chat.py`, `backend/market_evidence.py` | 후보 검증, 자료 조회와 API 키 없는 예시 추가 |
| `data/evidence/suseongmot/` | PDF 원본과 수성못 CSV 집계 저장. 제출 ZIP의 CSV에서 전체 상가 2,106개 ID와 카페 95개를 확인 |
| `frontend/` | 분석 예시 버튼, 후보와 보고서의 근거 표시 추가 |
| `requirements.txt`, `README.md` | PDF 파서 의존성과 실행·자료 안내 추가 |
| `tests/test_api.py` | 예시, 후보 연결, 보고서 재조회 회귀 검사 추가 |

- `python -m unittest discover -s tests`로 46개 테스트가 통과했습니다.
- `node --check frontend/app.js`와 `node --check frontend/api.js`가 통과했습니다.
- 서버에서 분석 화면의 HTTP 200 응답을 확인했습니다. 자동 브라우저 확인 중 Edge 렌더러가 종료되어 클릭 흐름은 미검증입니다.
- 실시간 외부 API와 카카오 지도 연동은 미검증입니다.
