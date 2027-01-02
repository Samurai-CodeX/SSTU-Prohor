"""Authenticate every request against the same sessions as Teacher Portal."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from teacher_auth import (
    AuthSession, AuthenticationError, TeacherAuthManager, request_account, require_admin,
)
from . import schemas

router = APIRouter(prefix="/auth", tags=["Account"])
bearer = HTTPBearer(auto_error=False)


def auth_manager(request: Request) -> TeacherAuthManager:
    return request.app.state.auth


Manager = Annotated[TeacherAuthManager, Depends(auth_manager)]


def authenticate(
    manager: Manager,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthSession:
    session = manager.get_session(credentials.credentials) if credentials else None
    if session is None:
        raise HTTPException(401, "Sign in with a valid session.", headers={"WWW-Authenticate": "Bearer"})
    return session


Session = Annotated[AuthSession, Depends(authenticate)]


async def admin_access(session: Session):
    # Set and reset in the same async task. FastAPI copies this context into
    # the worker thread that runs the synchronous service call.
    with request_account(require_admin(session.teacher)):
        yield


@router.post("/login")
def login(data: schemas.Login, manager: Manager, response: Response) -> schemas.Token:
    try:
        session = manager.login(data.identifier, data.password.get_secret_value())
    except AuthenticationError:
        raise HTTPException(401, "Invalid credentials.") from None
    response.headers["Cache-Control"] = "no-store"
    return schemas.Token(access_token=session.token, expires_at=session.expires_at)


@router.get("/me", response_model=schemas.Account)
def me(session: Session):
    return session.teacher


@router.post("/logout", status_code=204)
def logout(session: Session, manager: Manager):
    manager.logout(session.token)
