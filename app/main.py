"""Run independently with python -m uvicorn app.main:app --host 127.0.0.1."""
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

import database
from config import LIGHT_LOGO_PATH
from teacher_auth import AuthorizationError, TeacherAuthManager
from . import academic, auth, routines


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Use the desktop migration and backup path only on an explicit server start.
    database.init_db()
    app.state.auth = TeacherAuthManager(database.DATABASE_PATH)
    try:
        yield
    finally:
        app.state.auth.close()
        database.engine.dispose()


app = FastAPI(title="SSTU Prohor API", version="1.0", lifespan=lifespan)
for router in (auth.router, academic.router, routines.router):
    app.include_router(router, prefix="/api/v1")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).with_name("index.html"), media_type="text/html")


@app.get("/logo.svg", include_in_schema=False)
def logo():
    return FileResponse(LIGHT_LOGO_PATH, media_type="image/svg+xml")


@app.get("/health")
def health():
    with database.SessionLocal() as db:
        db.execute(text("SELECT revision FROM app_data_revision WHERE id = 1")).scalar_one()
    return {"status": "ok"}


@app.exception_handler(AuthorizationError)
async def forbidden(request: Request, error: AuthorizationError):
    return JSONResponse({"detail": "Administrator privileges required."}, status_code=403)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    # Omit raw inputs (including passwords) from validation responses.
    details = [{"loc": item["loc"], "msg": item["msg"]} for item in error.errors()]
    return JSONResponse({"detail": details}, status_code=422)


@app.exception_handler(ValueError)
async def rejected_change(request: Request, error: ValueError):
    return JSONResponse({"detail": str(error)}, status_code=422)


@app.exception_handler(IntegrityError)
@app.exception_handler(sqlite3.IntegrityError)
async def conflict(request: Request, error: Exception):
    return JSONResponse({"detail": "Change conflicts with existing records."}, status_code=409)


@app.exception_handler(SQLAlchemyError)
@app.exception_handler(sqlite3.Error)
async def database_error(request: Request, error: Exception):
    return JSONResponse({"detail": "Database unavailable. Try again later."}, status_code=503)
