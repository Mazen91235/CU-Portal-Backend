"""Builders that insert dummy rows straight into the test database."""

import itertools
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.entities.department import Department
from core.entities.exactRole import ExactRole
from core.entities.faculty import Faculty
from core.entities.pendingUser import PendingUser
from core.entities.role import Role
from core.entities.roleLink import RoleLink
from core.entities.subject import Subject
from core.entities.token import Token
from core.entities.user import User
from core.entities.userSubjectLink import UserSubjectLink
from core.entities.year import Year
from core.utils.timezoneHandler import TimezoneHandler

_counter = itertools.count(1)


def all_permissions() -> list[str]:
    return list(Role.RoleConfig.ROLES)


async def _add(db: AsyncSession, entity):
    db.add(entity)
    await db.commit()
    await db.refresh(entity)
    return entity


async def make_faculty(db, name="Faculty"):
    return await _add(db, Faculty(name=name))


async def make_department(db, faculty_id, name="Department", **extra):
    return await _add(db, Department(name=name, faculty_id=faculty_id, **extra))


async def make_year(db, value):
    return await _add(db, Year(year=value))


async def make_role(db, name, permissions):
    """Create a role and link it to exact-role rows named after each permission."""
    role = await _add(db, Role(name=name))
    if not permissions:
        return role
    existing = {
        e.name: e
        for e in (
            await db.execute(select(ExactRole).where(ExactRole.name.in_(permissions)))
        ).scalars()
    }
    missing = [ExactRole(name=p) for p in permissions if p not in existing]
    db.add_all(missing)
    await db.flush()
    exact_ids = [e.id for e in existing.values()] + [e.id for e in missing]
    db.add_all([RoleLink(role_id=role.id, exact_role_id=i) for i in exact_ids])
    await db.commit()
    return role


async def make_user(db, label, role_id, *, status=True, **extra):
    n = next(_counter)
    fields = dict(
        name=f"{label.title()} User",
        email=f"{label}{n}@test.example",
        phone=f"+2010000{n:05d}"[:13],
        gender="male",
        study_type="Mainstream",
        status=status,
        role_id=role_id,
    )
    fields.update(extra)
    return await _add(db, User(**fields))


async def make_refresh_token(db, user_id, *, valid=True, days=30):
    token = secrets.token_hex(16)
    await _add(
        db,
        Token(
            token=token,
            token_type=Token.TokenType.REFRESH_TOKEN["value"],
            expires_at=TimezoneHandler.now("UTC") + timedelta(days=days),
            is_valid=valid,
            user_id=user_id,
        ),
    )
    return token


async def make_subject(db, name, code, *, faculty_id, department_id, year_id, **extra):
    return await _add(
        db,
        Subject(
            name=name,
            code=code,
            faculty_id=faculty_id,
            department_id=department_id,
            year_id=year_id,
            **extra,
        ),
    )


async def register_subject(db, user_id, subject_id):
    return await _add(db, UserSubjectLink(user_id=user_id, subject_id=subject_id))


async def make_pending_user(db, label, **extra):
    """A user awaiting approval: inactive and with a PendingUser record."""
    user = await make_user(db, label, None, status=False, **extra)
    await _add(db, PendingUser(user_id=user.id))
    return user
