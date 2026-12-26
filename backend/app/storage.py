"""Schema revision 1. SQLAlchemy Core tables shared by SQLite and PostgreSQL."""

import hashlib
import os
import secrets
import time
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import (
    JSON,
    Column,
    Integer,
    Float,
    ForeignKey,
    MetaData,
    String,
    Table,
    create_engine,
    select,
)
from sqlalchemy.exc import IntegrityError

from backend.app.core.config import settings
from backend.app.core.schemas import SessionView

url = os.getenv("NIVO_DATABASE_URL", "sqlite:///./nivo.db").replace(
    "postgresql://", "postgresql+psycopg://", 1
)
engine = create_engine(url, pool_pre_ping=True)
schema = MetaData()


def table(name, *fields):
    return Table(name, schema, Column("id", String, primary_key=True), *fields)


def ref(name, target):
    return Column(name, String, ForeignKey(target + ".id"), nullable=False)


def owned(name, *fields):
    return table(
        name, ref("owner", "users"), *fields, Column("data", JSON, nullable=False)
    )


users = table("users", Column("name", String, unique=True), Column("password", String))
tokens = table("tokens", ref("owner", "users"), Column("expires", Float))
devices = owned("devices")
sessions = owned("sessions", ref("device_id", "devices"))
calibrations = owned(
    "calibration_sessions", Column("revision", Integer, nullable=False, default=0)
)
models = owned("models")
versions = owned(
    "model_versions",
    ref("model_id", "models"),
    ref("calibration_id", "calibration_sessions"),
    Column("created", Float),
)
events = owned("intent_events", ref("session_id", "sessions"))
requests = owned("ai_requests", ref("event_id", "intent_events"))


revisions = table("schema_revisions")


def migrate():
    """Apply additive migrations once, within a transaction."""
    with engine.begin() as conn:
        revisions.create(conn, checkfirst=True)
        if not conn.scalar(select(revisions.c.id).where(revisions.c.id == "001")):
            schema.create_all(conn)
            conn.execute(revisions.insert().values(id="001"))


def ensure_row(conn, t, **values):
    from sqlalchemy.dialects import postgresql, sqlite

    dialect = postgresql if conn.dialect.name == "postgresql" else sqlite
    conn.execute(
        dialect.insert(t).values(**values).on_conflict_do_nothing(index_elements=["id"])
    )


def get(t, key, owner):
    with engine.connect() as db:
        return db.scalar(select(t.c.data).where(t.c.id == key, t.c.owner == owner))


def history(owner):
    with engine.connect() as db:
        return list(
            db.scalars(
                select(versions.c.data)
                .where(versions.c.owner == owner)
                .order_by(versions.c.created.desc())
            )
        )


def save(s: SessionView, create=False, docket=None):
    data = s.model_dump(mode="json")
    with engine.begin() as db:
        if create:
            device = s.user_id + "-" + s.device
            ensure_row(db, devices, id=device, owner=s.user_id, data={"name": s.device})
            db.execute(
                sessions.insert().values(
                    id=s.id, owner=s.user_id, device_id=device, data=data
                )
            )
        else:
            db.execute(sessions.update().where(sessions.c.id == s.id).values(data=data))
        if docket:
            key = uuid4().hex
            db.execute(
                events.insert().values(
                    id=key, owner=s.user_id, session_id=s.id, data=data["intents"][-1]
                )
            )
            db.execute(
                requests.insert().values(
                    id=uuid4().hex,
                    owner=s.user_id,
                    event_id=key,
                    data={"request": docket, "result": s.results[-1]},
                )
            )


auth = APIRouter(prefix="/api/v1/auth")
passwords = PasswordHasher()


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=256)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue(owner):
    token = secrets.token_urlsafe(32)
    with engine.begin() as db:
        db.execute(
            tokens.insert().values(
                id=digest(token), owner=owner, expires=time.time() + 86400
            )
        )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 86400,
        "user_id": owner,
    }


def identify(header):
    if not header.startswith("Bearer "):
        return None
    with engine.connect() as db:
        return db.scalar(
            select(tokens.c.owner).where(
                tokens.c.id == digest(header[7:]), tokens.c.expires > time.time()
            )
        )


def current(request: Request):
    owner = identify(request.headers.get("authorization", ""))
    if not owner:
        raise HTTPException(401, "Valid bearer token required")
    return owner


@auth.post("/demo")
def demo():
    if settings.environment != "development":
        raise HTTPException(403, "Development only")
    owner = uuid4().hex
    with engine.begin() as db:
        db.execute(users.insert().values(id=owner))
    return issue(owner)


@auth.post("/register")
def register(body: Credentials):
    owner = uuid4().hex
    try:
        with engine.begin() as db:
            db.execute(
                users.insert().values(
                    id=owner, name=body.username, password=passwords.hash(body.password)
                )
            )
    except IntegrityError:
        raise HTTPException(409, "Username unavailable")
    return issue(owner)


@auth.post("/login")
def login(body: Credentials):
    with engine.connect() as db:
        row = db.execute(select(users).where(users.c.name == body.username)).first()
    try:
        if row and passwords.verify(row.password, body.password):
            return issue(row.id)
    except VerifyMismatchError:
        pass
    raise HTTPException(401, "Invalid credentials")


@auth.post("/logout")
def logout(request: Request):
    current(request)
    with engine.begin() as conn:
        conn.execute(
            tokens.delete().where(
                tokens.c.id == digest(request.headers["authorization"][7:])
            )
        )
    return {"status": "signed out"}


if __name__ == "__main__":
    migrate()
