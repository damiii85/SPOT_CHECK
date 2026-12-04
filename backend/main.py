"""FastAPI entry point."""
from contextlib import asynccontextmanager
import mimetypes

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from backend.api.chat import router as chat_router
from backend.api.logs import router as logs_router
from backend.api.reports import router as reports_router

from backend.config import PROJECT_ROOT, load_settings
from backend.storage.database import initialize_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    await run_in_threadpool(initialize_database, settings.database_path)
    app.state.settings = settings
    yield


app = FastAPI(title="SPOT CHECK", lifespan=lifespan)
app.include_router(chat_router)
app.include_router(reports_router)
app.include_router(logs_router)


class FrontendFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


# ES modules require a JavaScript MIME type even if Windows registers .js as text/plain.
mimetypes.add_type("text/javascript", ".js")
app.mount("/spotcheck", FrontendFiles(directory=PROJECT_ROOT / "frontend", html=True), name="frontend")


@app.get("/frontend", include_in_schema=False)
@app.get("/frontend/", include_in_schema=False)
def old_frontend_url() -> RedirectResponse:
    return RedirectResponse("/spotcheck/", status_code=308)


@app.get("/api/map-config")
def map_config(request: Request) -> dict[str, str | None]:
    return {"kakao_map_js_key": request.app.state.settings.kakao_map_js_key}


def error_response(status_code, code, message, headers=None):
    return JSONResponse(
        status_code=status_code, content={"error": {"code": code, "message": message}},
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, error: RequestValidationError):
    return error_response(422, "INVALID_INPUT", "Check the request fields.")


@app.exception_handler(HTTPException)
async def http_error(request: Request, error: HTTPException):
    detail = error.detail
    code = detail if isinstance(detail, str) and detail.isupper() and detail.replace("_", "").isalpha() else f"HTTP_{error.status_code}"
    messages = {404: "The requested resource was not found.", 409: "The session changed. Please retry.", 422: "Check the request fields."}
    return error_response(error.status_code, code, messages.get(error.status_code, "The request could not be processed."), error.headers)


@app.exception_handler(Exception)
async def internal_error(request: Request, error: Exception):
    return error_response(500, "INTERNAL_ERROR", "The request could not be processed.")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
