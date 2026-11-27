from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select

from app.api.audit import record_audit
from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.auth.security import create_access_token, hash_password, verify_password
from app.core.rate_limit import auth_limiter, client_key
from app.database.models import User, Workspace, WorkspaceMember, WorkspaceRole
from app.schemas.api import LoginRequest, RegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

# Equalise timing between unknown-email and wrong-password logins.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


@router.post("/register", response_model=TokenResponse, status_code=201)
def register(body: RegisterRequest, request: Request, db: DbSession, settings: AppSettings):
    auth_limiter.check(client_key(request))
    email = body.email.lower()
    if db.scalar(select(func.count()).select_from(User).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    user = User(email=email, display_name=body.display_name, password_hash=hash_password(body.password))
    workspace = Workspace(name=f"{body.display_name or email.split('@')[0]}'s workspace")
    db.add_all([user, workspace])
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))
    record_audit(db, request, "user.register", user_id=user.id, workspace_id=workspace.id)
    db.commit()
    token, ttl = create_access_token(user.id, settings)
    return TokenResponse(access_token=token, expires_in=ttl)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, db: DbSession, settings: AppSettings):
    auth_limiter.check(client_key(request))
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not valid or not user.is_active:
        record_audit(db, request, "user.login_failed")
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    record_audit(db, request, "user.login", user_id=user.id)
    db.commit()
    token, ttl = create_access_token(user.id, settings)
    return TokenResponse(access_token=token, expires_in=ttl)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser):
    return user
