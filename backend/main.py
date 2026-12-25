"""Twiggy Genie FastAPI application and initial account endpoints."""

import uuid
from contextlib import asynccontextmanager

from argon2.exceptions import HashingError
from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from allergens import normalize_allergen
from auth import (
    TOKEN_TTL_MINUTES,
    authenticate_user,
    create_access_token,
    get_current_user,
    get_db,
    hash_password,
)
from cart import router as cart_router
from db import ensure_schema, engine
from genie import router as genie_router
from hosting import configure, mcp_security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from models import User
from mcp_server import mcp, mcp_asgi_app
from orders import router as orders_router
from schemas import (
    ALLOWED_ALLERGENS,
    EvalTokenRequest,
    LoginRequest,
    ProfileInput,
    ProfileResponse,
    ProfileUpdate,
    SignupRequest,
    TokenResponse,
)
from search import router as search_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_schema()
    mcp_asgi_app.app = mcp.streamable_http_app(transport_security=mcp_security())
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie API", version="0.2.0", lifespan=lifespan)
configure(app)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, exc):
    # FastAPI defaults include the submitted input, which can contain passwords.
    issues = [{"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]}
              for issue in exc.errors()]
    return JSONResponse({"detail": issues}, status_code=422)


app.include_router(search_router)
app.include_router(cart_router)
app.include_router(orders_router)
app.include_router(genie_router)


@app.get("/health")
def health() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok", "database": "connected"}


def profile_response(user: User) -> ProfileResponse:
    return ProfileResponse(
        id=user.id,
        email=user.email,
        address=user.address,
        city=user.city,
        latitude=user.latitude,
        longitude=user.longitude,
        diet=user.diet,
        allergens=[
            normalized if (normalized := normalize_allergen(value)) in ALLOWED_ALLERGENS else value
            for value in user.allergens
        ],
        default_budget=user.default_budget,
    )


def token_response(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id),
        expires_in=TOKEN_TTL_MINUTES * 60,
    )


@app.post("/api/auth/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, session: Session = Depends(get_db)) -> TokenResponse:
    user = User(
        id=str(uuid.uuid4()),
        email=str(payload.email).strip().casefold(),
        password_hash=hash_password(payload.password),
        **payload.profile.model_dump(),
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists") from exc
    session.refresh(user)
    return token_response(user)


@app.post("/api/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, session: Session = Depends(get_db)) -> TokenResponse:
    user = authenticate_user(session, str(payload.email), payload.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token_response(user)


@app.get("/api/profile", response_model=ProfileResponse)
def get_profile(user: User = Depends(get_current_user)) -> ProfileResponse:
    return profile_response(user)


@app.patch("/api/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfileUpdate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ProfileResponse:
    changes = payload.model_dump(exclude_unset=True)
    merged = {
        "address": user.address,
        "city": user.city,
        "latitude": user.latitude,
        "longitude": user.longitude,
        "diet": user.diet,
        "allergens": user.allergens,
        "default_budget": user.default_budget,
    }
    merged.update(changes)
    try:
        validated = ProfileInput.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Invalid profile update") from exc
    for field, value in validated.model_dump().items():
        setattr(user, field, value)
    session.commit()
    session.refresh(user)
    return profile_response(user)


@app.post("/api/eval/token")
def eval_token(payload: EvalTokenRequest, session: Session = Depends(get_db)) -> dict[str, str]:
    # A new random user is always inserted. This route never queries existing
    # accounts and never accepts a user ID, so it cannot mint their token.
    eval_user = User(
        id=str(uuid.uuid4()),
        email=f"eval+{uuid.uuid4().hex}@example.com",
        password_hash=hash_password(uuid.uuid4().hex + uuid.uuid4().hex),
        address=None,
        city=payload.city,
        latitude=None,
        longitude=None,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.budget,
        is_eval_user=True,
    )
    try:
        session.add(eval_user)
        session.commit()
    except (IntegrityError, HashingError) as exc:
        session.rollback()
        raise HTTPException(status_code=500, detail="Could not create isolated eval user") from exc
    return {"token": create_access_token(eval_user.id)}


# Keep the catch-all MCP mount after every FastAPI route. The SDK app exposes
# the Streamable HTTP transport at /mcp and owns its session manager lifecycle.
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if (dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def ui():
        return FileResponse(dist / "index.html")

app.mount("/", mcp_asgi_app)
