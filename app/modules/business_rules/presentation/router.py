"""Endpoints of Reglas de negocio (``/business-rules``, module ``reglas-negocio``)."""

from __future__ import annotations

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.app_container import ApplicationContainer
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.business_rules.application.service import BusinessRulesService
from app.modules.business_rules.domain.document import RuleDocument

MODULE = "reglas-negocio"

router = APIRouter(dependencies=[Depends(require_permission(MODULE))])
_service = Depends(Provide[ApplicationContainer.v1_container.business_rules_service])


class RuleRefResponse(BaseModel):
    id: str
    titulo: str


class DocumentSummaryResponse(BaseModel):
    slug: str
    titulo: str
    resumen: str
    # Module keys of the catalog the document covers.
    modulos: list[str]
    reglas: list[RuleRefResponse]


class DocumentResponse(DocumentSummaryResponse):
    # Without the front matter, with the values of Ajuste de criterios in place.
    markdown: str
    # False when those values are the defaults: Ajuste de criterios could not be read.
    valores_vigentes: bool


def _summary(document: RuleDocument) -> dict[str, object]:
    return {
        "slug": document.slug,
        "titulo": document.title,
        "resumen": document.summary,
        "modulos": list(document.modules),
        "reglas": [RuleRefResponse(id=rule.id, titulo=rule.title) for rule in document.rules],
    }


@router.get("", response_model=list[DocumentSummaryResponse], summary="The rule documents")
@inject
async def documents(
    service: BusinessRulesService = _service,
) -> list[DocumentSummaryResponse]:
    """Every rule document of BI's modules, in order, with the titles of its rules."""

    return [DocumentSummaryResponse(**_summary(doc)) for doc in await service.list()]


@router.get("/{slug}", response_model=DocumentResponse, summary="One rule document")
@inject
async def document(
    slug: str,
    service: BusinessRulesService = _service,
) -> DocumentResponse:
    """The document in Markdown with the values of Ajuste de criterios in force; 404 when
    the slug does not exist."""

    found = await service.get(slug)
    return DocumentResponse(
        **_summary(found.document), markdown=found.markdown, valores_vigentes=found.live
    )
