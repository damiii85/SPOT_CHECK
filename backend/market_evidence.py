"""Read the archived second project's Suseongmot evidence."""

from functools import lru_cache
import json
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from backend.config import PROJECT_ROOT


DATA = PROJECT_ROOT / "data/evidence/suseongmot"
PDF = DATA / "market-report.pdf"
SNAPSHOT = DATA / "store-snapshot.json"


@lru_cache(maxsize=4)
def _pdf_evidence(path, modified):
    page = PdfReader(path).pages[5]
    text = page.extract_text(extraction_mode="layout").split("출처:", 1)[0]
    paragraphs = [" ".join(block.split()) for block in re.split(r"\n\s*\n", text) if block.strip()]
    if not paragraphs or "수성못(두산동)" not in paragraphs[0]:
        raise ValueError("Unexpected report section")
    return "\n\n".join(paragraphs[1:])


def evidence_for(candidate):
    name = re.sub(r"\s+", "", candidate.get("name", ""))
    district = str(candidate.get("district_code", ""))
    if not district.startswith("27260") or not re.fullmatch(
        r"수성못(?:역(?:대구3호선|3호선)?)?", name
    ):
        return {"status": "outside_coverage"}

    evidence = {}
    try:
        text = _pdf_evidence(PDF, PDF.stat().st_mtime_ns)
        evidence["pdf"] = {
            "file": "상권보고서.pdf", "page": 6, "scope": "보고서의 수성못(두산동) 상권 경계",
            "period": "2026.06~07", "excerpt": text,
        }
    except (OSError, PdfReadError, IndexError, ValueError):
        pass

    try:
        evidence["stores"] = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"status": "available" if evidence else "unavailable", **evidence}
