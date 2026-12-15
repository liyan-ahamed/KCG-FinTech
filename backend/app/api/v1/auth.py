from fastapi import APIRouter, HTTPException, Response, status

from app.api.dependencies import DB, CurrentUser
from app.schemas.business import LoginRequest, RefreshRequest, TokenPair, UserCreate, UserResponse
from app.services import auth

router = APIRouter(prefix="/auth", tags=["auth"])
_INVALID = HTTPException(status_code=401, detail="Invalid credentials",
                         headers={"WWW-Authenticate": "Bearer"})


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(body: UserCreate, db: DB):
    try:
        user = auth.register(db, body.email, body.full_name, body.password)
    except auth.DuplicateEmailError:
        raise HTTPException(status_code=409, detail="Email is already registered")
    db.commit()
    return user


@router.post("/login", response_model=TokenPair)
def login(body: LoginRequest, db: DB):
    try:
        pair = auth.login(db, body.email, body.password)
    except auth.AuthError:
        raise _INVALID
    db.commit()
    return pair


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshRequest, db: DB):
    try:
        pair = auth.refresh(db, body.refresh_token)
    except auth.AuthError:
        raise _INVALID
    db.commit()
    return pair


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshRequest, user: CurrentUser, db: DB):
    auth.logout(db, body.refresh_token, user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser):
    return user
