"""API-test fixtures: real PostgreSQL, real migrations, real app, dummy data.

The schema is created once by `scripts/ci_db_setup.sh` (Alembic + stored
functions). Before EVERY test all tables are truncated and a small baseline
dataset is inserted, so each test starts from a known state.
"""

from dataclasses import dataclass

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tests.api import factories


@dataclass
class Seed:
    faculty_id: int
    department_id: int
    year_ids: list[int]
    subject_ids: list[int]  # [registered by everyone, registered by nobody]
    users: dict[str, int]  # label -> user id
    tokens: dict[str, str]  # label -> refresh token (cookie value)


@pytest_asyncio.fixture(scope="session")
async def db_engine():
    from core.utils.databaseHandler import DatabaseHandler

    engine = create_async_engine(DatabaseHandler.get_db_url(), poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db(db_engine):
    """Truncate everything, then hand out a session for seeding/inspection."""
    from core.entities.base import Base

    tables = list(Base.metadata.tables)
    async with db_engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE "
                + ", ".join(f'"{t}"' for t in tables)
                + " RESTART IDENTITY CASCADE"
            )
        )
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def seed(db: AsyncSession) -> Seed:
    faculty = await factories.make_faculty(db, "Faculty of Science")
    department = await factories.make_department(db, faculty.id, "Computer Science")
    years = [await factories.make_year(db, 2024), await factories.make_year(db, 2025)]

    admin_role = await factories.make_role(db, "admin", list(factories.all_permissions()))
    student_role = await factories.make_role(db, "student", [])
    limited_role = await factories.make_role(db, "limited admin", ["Add Years"])

    placement = dict(
        faculty_id=faculty.id, department_id=department.id, year_id=years[0].id
    )
    admin = await factories.make_user(db, "admin", admin_role.id, **placement)
    student = await factories.make_user(db, "student", student_role.id, **placement)
    limited = await factories.make_user(db, "limited", limited_role.id, **placement)

    users = {"admin": admin.id, "student": student.id, "limited": limited.id}

    placement_ids = dict(
        faculty_id=faculty.id, department_id=department.id, year_id=years[0].id
    )
    subjects = [
        await factories.make_subject(db, "Algorithms", "CS101", **placement_ids),
        await factories.make_subject(db, "Databases", "CS102", **placement_ids),
    ]
    for user_id in users.values():  # everyone is registered in the first subject only
        await factories.register_subject(db, user_id, subjects[0].id)
    tokens = {
        label: await factories.make_refresh_token(db, user_id)
        for label, user_id in users.items()
    }
    return Seed(
        faculty_id=faculty.id,
        department_id=department.id,
        year_ids=[y.id for y in years],
        subject_ids=[s.id for s in subjects],
        users=users,
        tokens=tokens,
    )


@pytest.fixture(scope="session")
def app():
    from app import app as fastapi_app

    return fastapi_app


def _client(app, token: str | None):
    cookies = {"token": token} if token else None
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        cookies=cookies,
    )


@pytest_asyncio.fixture
async def anon_client(app, seed):
    async with _client(app, None) as c:
        yield c


@pytest_asyncio.fixture
async def student_client(app, seed):
    async with _client(app, seed.tokens["student"]) as c:
        yield c


@pytest_asyncio.fixture
async def admin_client(app, seed):
    async with _client(app, seed.tokens["admin"]) as c:
        yield c


@pytest_asyncio.fixture
async def limited_client(app, seed):
    async with _client(app, seed.tokens["limited"]) as c:
        yield c


@pytest_asyncio.fixture
async def client_with(app, db, seed):
    """Factory: an authenticated client whose role has exactly the given permissions."""
    clients = []

    async def _make(*permissions: str, label: str = "custom"):
        role = await factories.make_role(db, f"{label} role", list(permissions))
        user = await factories.make_user(
            db,
            label,
            role.id,
            faculty_id=seed.faculty_id,
            department_id=seed.department_id,
            year_id=seed.year_ids[0],
        )
        await factories.register_subject(db, user.id, seed.subject_ids[0])
        token = await factories.make_refresh_token(db, user.id)
        client = _client(app, token)
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.aclose()
