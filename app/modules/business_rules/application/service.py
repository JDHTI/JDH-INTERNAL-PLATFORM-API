"""Reglas de negocio: the business rules of BI's modules, as BI reads them (2026-12-15)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.errors import NotFoundError
from app.modules.business_rules.domain.document import RuleDocument
from app.modules.business_rules.domain.ports import RuleDocuments, RuleValuesSource
from app.modules.business_rules.domain.values import render

_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class RenderedDocument:
    """A document ready to show: its markers replaced by the values in force."""

    document: RuleDocument
    markdown: str
    # False when the values are the defaults: Ajuste de criterios could not be read.
    live: bool


class BusinessRulesService:
    """List and show the rule documents of ``docs/reglas``. Read only."""

    def __init__(self, documents: RuleDocuments, values: RuleValuesSource) -> None:
        """Create the service.

        Args:
            documents (RuleDocuments): The rule documents of the deploy.
            values (RuleValuesSource): The values of Ajuste de criterios the markers show.
        """

        self.documents = documents
        self.values = values

    async def list(self) -> list[RuleDocument]:
        """Every document, by its ``orden`` and then its title.

        Returns:
            list[RuleDocument]: The documents with their rules, without the values.
        """

        found = await self.documents.documents()
        return sorted(found, key=lambda doc: (doc.order, doc.title))

    async def get(self, slug: str) -> RenderedDocument:
        """One document with the values in force.

        Args:
            slug (str): The document's file name without ``.md``.

        Returns:
            RenderedDocument: The document, its Markdown with the values and whether they
            are live.

        Raises:
            NotFoundError: No document has that slug.
        """

        document = None
        if _SLUG.match(slug):
            document = next(
                (doc for doc in await self.documents.documents() if doc.slug == slug), None
            )
        if document is None:
            raise NotFoundError(f"No existe el documento de reglas «{slug}»")
        values = await self.values.values()
        return RenderedDocument(document, render(document.body, values), values.live)
