"""Table of Actualización de maestros (migration ``0113_master_refreshes``).

- ``master_refreshes``: every refresh a person asked for, with the DWH run it followed and
  how it ended. At most one open refresh per master.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class MasterRefreshModel(Base):
    """A refresh of a DWH master."""

    __tablename__ = "master_refreshes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('esperando', 'en_cola', 'corriendo', 'exitosa', 'fallida')",
            name="ck_master_refreshes_status",
        ),
        Index("ix_master_refreshes_requested_at", "requested_at"),
        Index("ix_master_refreshes_master_requested_at", "master", "requested_at"),
        # One open refresh per master: two people asking at once never launch it twice.
        Index(
            "uq_master_refreshes_open",
            "master",
            unique=True,
            postgresql_where=text("status IN ('esperando', 'en_cola', 'corriendo')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    master: Mapped[str] = mapped_column(String(40), nullable=False)
    sequence: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    requested_by: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dwh_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    joined: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    corrida_id: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None] = mapped_column(Integer)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    follow_up_jobs: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


__all__ = ["MasterRefreshModel"]
