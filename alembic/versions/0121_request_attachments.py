"""Supporting documents of internal support requests.

- ``internal_support_request_documents``: links an internal support request (JDH margin
  exception or supplier margin request) to a document of the document manager, the proof a
  reviewer attaches when approving or rejecting it. Optional, and only on the request: the
  supports an approval creates do not get it. Deleting either side removes the link.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0121_request_attachments"
down_revision: str | Sequence[str] | None = "0120_platform_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the links table."""

    op.create_table(
        "internal_support_request_documents",
        sa.Column(
            "request_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("internal_support_requests.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("linked_by", sa.String(320), nullable=False),
        sa.Column(
            "linked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_internal_support_request_documents_document",
        "internal_support_request_documents",
        ["document_id"],
    )


def downgrade() -> None:
    """Drop the links; the documents stay in the document manager."""

    op.drop_index(
        "ix_internal_support_request_documents_document",
        table_name="internal_support_request_documents",
    )
    op.drop_table("internal_support_request_documents")
