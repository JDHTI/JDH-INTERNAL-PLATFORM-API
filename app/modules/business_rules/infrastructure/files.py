"""The rule documents of ``docs/reglas``, read once per process.

They change only with a deploy: the Dockerfile copies the folder into the image.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.modules.business_rules.domain.document import RuleDocument, parse_document

DEFAULT_ROOT = Path(__file__).resolve().parents[4] / "docs" / "reglas"


class FolderDocuments:
    """The ``*.md`` files of a folder, parsed and kept in memory."""

    def __init__(self, root: Path | str = DEFAULT_ROOT) -> None:
        """Create the reader.

        Args:
            root (Path | str): The folder of the rule documents.
        """

        self.root = Path(root)
        self._documents: list[RuleDocument] | None = None

    def _read(self) -> list[RuleDocument]:
        if not self.root.is_dir():
            return []
        return [
            parse_document(path.stem, path.read_text(encoding="utf-8"))
            for path in sorted(self.root.glob("*.md"))
        ]

    async def documents(self) -> list[RuleDocument]:
        """Every document of the folder, read the first time and kept.

        Returns:
            list[RuleDocument]: The parsed documents; none when the folder is missing.
        """

        if self._documents is None:
            self._documents = await asyncio.to_thread(self._read)
        return list(self._documents)
