"""SQLAlchemy models owned by the training module."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base

_TZ = DateTime(timezone=True)


class TrainingRouteModel(Base):
    __tablename__ = "training_routes"
    __table_args__ = (
        # The general route has no owner; every other route has one.
        CheckConstraint(
            "is_general = (owner_area_id IS NULL)", name="ck_training_routes_general_owner"
        ),
        Index(
            "uq_training_routes_one_general",
            "is_general",
            unique=True,
            postgresql_where=text("is_general"),
        ),
        Index("ix_training_routes_owner_area_id", "owner_area_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # RESTRICT: an area cannot be deleted while it owns routes.
    owner_area_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("areas.id", ondelete="RESTRICT")
    )
    is_general: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_by: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        _TZ, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TrainingRouteAreaModel(Base):
    """One area of a route's audience."""

    __tablename__ = "training_route_areas"
    __table_args__ = (Index("ix_training_route_areas_area_id", "area_id"),)

    route_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_routes.id", ondelete="CASCADE"), primary_key=True
    )
    area_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("areas.id", ondelete="CASCADE"), primary_key=True
    )


class TrainingRouteUserModel(Base):
    """A route assigned to one person directly, whatever their area: they see every section."""

    __tablename__ = "training_route_users"
    __table_args__ = (
        UniqueConstraint("route_id", "user_id", name="uq_training_route_users_route_user"),
        Index("ix_training_route_users_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    route_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_routes.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assigned_by: Mapped[str] = mapped_column(String(320), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)


class TrainingSectionModel(Base):
    __tablename__ = "training_sections"
    __table_args__ = (Index("ix_training_sections_route_position", "route_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    route_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_routes.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    for_everyone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        _TZ, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TrainingSectionRoleModel(Base):
    """An area role that sees a section."""

    __tablename__ = "training_section_roles"
    __table_args__ = (Index("ix_training_section_roles_role_id", "role_id"),)

    section_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("training_sections.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # CASCADE: a deleted role stops seeing the section.
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("area_roles.id", ondelete="CASCADE"), primary_key=True
    )


class TrainingStepModel(Base):
    __tablename__ = "training_steps"
    __table_args__ = (
        CheckConstraint("kind IN ('documento', 'enlace', 'sig')", name="ck_training_steps_kind"),
        CheckConstraint(
            "(kind = 'documento' AND document_id IS NOT NULL AND url IS NULL "
            "AND sig_modulo IS NULL) OR "
            "(kind = 'enlace' AND url IS NOT NULL AND document_id IS NULL "
            "AND sig_modulo IS NULL) OR "
            "(kind = 'sig' AND sig_modulo IS NOT NULL AND document_id IS NULL AND url IS NULL)",
            name="ck_training_steps_target",
        ),
        CheckConstraint(
            "sig_modulo IS NULL OR sig_modulo IN ('cultura', 'gestion', 'sst-cumplimiento')",
            name="ck_training_steps_sig_modulo",
        ),
        CheckConstraint(
            "passing_score IS NULL OR passing_score BETWEEN 0 AND 100",
            name="ck_training_steps_passing_score",
        ),
        Index("ix_training_steps_section_position", "section_id", "position"),
        Index("ix_training_steps_document_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_sections.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # RESTRICT: the Documentos module answers 409 for a document a route uses.
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="RESTRICT")
    )
    url: Mapped[str | None] = mapped_column(String(2000))
    sig_modulo: Mapped[str | None] = mapped_column(String(40))
    passing_score: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        _TZ, server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TrainingQuestionModel(Base):
    __tablename__ = "training_questions"
    __table_args__ = (
        CheckConstraint("correct_index >= 0", name="ck_training_questions_correct_index"),
        Index("ix_training_questions_step_position", "step_id", "position"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_steps.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    correct_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class TrainingAttendanceModel(Base):
    """A person confirmed they attended a step: once per person and step."""

    __tablename__ = "training_attendance"
    __table_args__ = (
        UniqueConstraint("user_id", "step_id", name="uq_training_attendance_user_step"),
        Index("ix_training_attendance_step_id", "step_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # RESTRICT: a step someone attended is not deleted (unpublish the route instead).
    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_steps.id", ondelete="RESTRICT"), nullable=False
    )
    attended_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)


class TrainingAttemptModel(Base):
    """One graded attempt at a step's quiz; every attempt is kept."""

    __tablename__ = "training_attempts"
    __table_args__ = (
        CheckConstraint("score BETWEEN 0 AND 100", name="ck_training_attempts_score"),
        CheckConstraint(
            "correct_count >= 0 AND correct_count <= total", name="ck_training_attempts_counts"
        ),
        Index("ix_training_attempts_user_step", "user_id", "step_id"),
        Index("ix_training_attempts_step_id", "step_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("training_steps.id", ondelete="RESTRICT"), nullable=False
    )
    answers: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    correct_count: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    total: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(_TZ, server_default=func.now(), nullable=False)
