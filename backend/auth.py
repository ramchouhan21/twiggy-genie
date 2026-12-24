"""Password hashing, signed bearer tokens, and current-user lookup."""

import os
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from db import SessionLocal
from models import User

AUTH_SECRET_KEY = os.getenv("AUTH_SECRET_KEY", "")
if len(AUTH_SECRET_KEY.encode("utf-8")) < 32:
    raise RuntimeError("AUTH_SECRET_KEY must be configured with at least 32 bytes in backend/.env.")

try:
    TOKEN_TTL_MINUTES = int(os.getenv("AUTH_TOKEN_TTL_MINUTES", "30"))
except ValueError as exc:
    raise RuntimeError("AUTH_TOKEN_TTL_MINUTES must be an integer.") from exc
if not 1 <= TOKEN_TTL_MINUTES <= 1440:
    raise RuntimeError("AUTH_TOKEN_TTL_MINUTES must be between 1 and 1440.")

password_hasher = PasswordHasher()
bearer_scheme = HTTPBearer(auto_error=False)

# Equalize the expensive Argon2 work for unknown email addresses.
_dummy_hash = password_hasher.hash("twiggy-genie-invalid-login-dummy-value")


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHash):
        return False


def create_access_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": user_id,
        "iat": now,
        "exp": now + timedelta(minutes=TOKEN_TTL_MINUTES),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(claims, AUTH_SECRET_KEY, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    return jwt.decode(
        token,
        AUTH_SECRET_KEY,
        algorithms=["HS256"],
        options={"require": ["sub", "iat", "exp", "jti"]},
    )


def get_db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired bearer token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = claims["sub"]
        uuid.UUID(user_id)
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        raise unauthorized
    user = session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise unauthorized
    return user


def authenticate_user(session: Session, email: str, password: str) -> User | None:
    normalized_email = email.strip().casefold()
    user = session.scalar(select(User).where(User.email == normalized_email))
    candidate_hash = user.password_hash if user else _dummy_hash
    password_matches = verify_password(candidate_hash, password)
    if user is None or not password_matches:
        return None
    if password_hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        session.commit()
    return user
