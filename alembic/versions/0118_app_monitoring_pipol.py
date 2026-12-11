"""The platform's monitored host moves from ``intranet.jdh.com.co`` to ``pipol.jdh.com.co``.

``pipol.jdh.com.co`` is the final name of the platform (and ``cms-pipol.jdh.com.co`` of its
CMS). Only the row that still holds the host ``0053`` set changes: one edited from
Monitoreo → Aplicativos keeps what TI wrote.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0118_app_monitoring_pipol"
down_revision: str | Sequence[str] | None = "0117_guaranteed_margin_value"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SLUG = "intranet"
_OLD = "https://intranet.jdh.com.co"
_NEW = "https://pipol.jdh.com.co"

_UPDATE = sa.text(
    "UPDATE app_mon_aplicativos SET url_base = :new, actualizado_en = now() "
    "WHERE slug = :slug AND url_base = :old"
)


def upgrade() -> None:
    """Point the platform's row at ``pipol.jdh.com.co``."""

    op.execute(_UPDATE.bindparams(slug=_SLUG, old=_OLD, new=_NEW))


def downgrade() -> None:
    """Back to ``intranet.jdh.com.co``, only where the URL is still the moved one."""

    op.execute(_UPDATE.bindparams(slug=_SLUG, old=_NEW, new=_OLD))
