"""Report CRUD and visit conflict warnings."""
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from backend.api.schemas import Limit, Offset, ReportCreate, ReportDetail, ReportPage, ReportResult, ReportUpdate
from backend.storage.repositories import delete_report, report_detail, report_list, store_report


router = APIRouter(prefix="/api/reports", tags=["reports"])


def _save(request, payload, report_id=None):
    try:
        return store_report(request.app.state.settings.database_path, payload, report_id)
    except LookupError as error:
        raise HTTPException(404, str(error.args[0])) from None
    except ValueError:
        raise HTTPException(422, "INVALID_CANDIDATE") from None


@router.post("", status_code=201, response_model=ReportResult)
def create(body: ReportCreate, request: Request):
    return _save(request, body.model_dump(mode="json"))


@router.get("", response_model=ReportPage)
def list_reports(request: Request, limit: Limit = 20, offset: Offset = 0):
    return report_list(request.app.state.settings.database_path, limit, offset)


@router.get("/{report_id}", response_model=ReportDetail)
def detail(report_id: UUID, request: Request):
    report = report_detail(request.app.state.settings.database_path, str(report_id))
    if report is None:
        raise HTTPException(404, "REPORT_NOT_FOUND")
    return report


@router.patch("/{report_id}", response_model=ReportResult)
def update(report_id: UUID, body: ReportUpdate, request: Request):
    return _save(request, body.model_dump(mode="json", exclude_unset=True), str(report_id))


@router.delete("/{report_id}", status_code=204)
def delete(report_id: UUID, request: Request):
    if not delete_report(request.app.state.settings.database_path, str(report_id)):
        raise HTTPException(404, "REPORT_NOT_FOUND")
    return Response(status_code=204)
