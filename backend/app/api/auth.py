"""
Auth endpoints: login, logout, current session.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.auth import SessionInfo, clear_session, issue_session, require_session, verify_credentials

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class SessionResponse(BaseModel):
    username: str


@router.post("/login", response_model=SessionResponse)
def login(body: LoginRequest, response: Response):
    # Sync endpoint: argon2 verification is CPU-bound and runs in the threadpool.
    if not verify_credentials(body.username, body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario o contraseña incorrectos.")
    issue_session(response, amr=["pwd"])
    return SessionResponse(username=body.username)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    clear_session(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=SessionResponse)
def me(session: SessionInfo = Depends(require_session)):
    return SessionResponse(username=session.username)
