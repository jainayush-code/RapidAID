from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy.exc import IntegrityError

from app.core.crypto import digest
from app.core.db import Db
from app.identity import service
from app.identity.domain import Role
from app.identity.models import User
from app.identity.security import CurrentUser, create_access_token, hash_password

router = APIRouter(prefix="/auth", tags=["accounts"])
COOKIE = "refresh_token"
COOKIE_PATH = "/api/v1/auth"
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE)]


class SignUp(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class SignIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=128)


class AccessToken(BaseModel):
    access_token: str


class Demo(BaseModel):
    password: str | None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: Role
    hospital_id: int | None


async def limit(request: Request, key: str, maximum: int, seconds: int) -> None:
    limiter = request.app.state.limiter
    if not await limiter.allow(key, maximum, seconds, fail_open=False):
        raise HTTPException(
            429, "Too many attempts. Try again later", headers={"Retry-After": str(seconds)}
        )


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(service.REFRESH_LIFETIME.total_seconds()),
        path=COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=request.app.state.settings.environment == "production",
    )


@router.post("/register", status_code=201)
async def register(body: SignUp, request: Request, session: Db) -> UserOut:
    await limit(request, f"register:{client_address(request)}", 20, 3600)
    # The role is fixed here: no request can ask for more.
    user = User(
        email=body.email.lower(),
        password_hash=await hash_password(body.password),
        role=Role.CALLER,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "This email already has an account") from None
    return UserOut.model_validate(user)


@router.get("/demo")
async def demo(request: Request) -> Demo:
    """On a public demo, the password that all demo accounts share. Otherwise null."""
    shared = request.app.state.settings.demo_password
    return Demo(password=shared.get_secret_value() if shared else None)


@router.post("/login")
async def login(body: SignIn, request: Request, response: Response, session: Db) -> AccessToken:
    address = client_address(request)
    await limit(request, f"login:{address}", 100, 60)
    await limit(request, f"login:{address}:{digest(body.email.lower())}", 10, 300)
    user = await service.check_password(session, body.email, body.password)
    if user is None:
        raise HTTPException(401, "Wrong email or password")
    set_cookie(request, response, service.start_session(session, user.id))
    await session.commit()
    return AccessToken(access_token=create_access_token(user.id, request.app.state.settings))


@router.post("/refresh")
async def refresh(
    request: Request, response: Response, session: Db, token: RefreshCookie = None
) -> AccessToken:
    rotated = await service.rotate(session, token) if token else None
    await session.commit()  # also saves the ending of a stolen session
    if rotated is None:
        raise HTTPException(401, "Sign in again")
    user_id, new_token = rotated
    set_cookie(request, response, new_token)
    return AccessToken(access_token=create_access_token(user_id, request.app.state.settings))


@router.post("/logout", status_code=204)
async def logout(response: Response, session: Db, token: RefreshCookie = None) -> None:
    found = await service.find_token(session, token) if token else None
    if found:
        await service.end_session(session, found.family)
        await session.commit()
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
