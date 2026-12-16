"""Internal support requests: asked from a quotation, decided by BI or a reviewer.

Whoever quotes asks from a customer quotation; BI or a designated reviewer decides. Margins are
fractions (``"0.16"``); dates ``YYYY-MM-DD``.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.app_container import ApplicationContainer
from app.core.errors import InvalidInputError
from app.modules.areas.presentation.dependencies import require_permission
from app.modules.commercial_masters.domain.margins import MARGIN_LABELS
from app.modules.identity.domain.principal import Principal
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.supplier_supports.application.deletions import SupportDeletionService
from app.modules.supplier_supports.application.internal_requests import (
    MAX_PAGE_SIZE,
    InternalRequestService,
)
from app.modules.supplier_supports.application.request_attachments import (
    InternalRequestAttachmentService,
)
from app.modules.supplier_supports.domain.attachments import FileUpload, RequestAttachment
from app.modules.supplier_supports.domain.internal_requests import (
    MAX_ITEMS,
    Approver,
    AskedItem,
    InternalRequest,
    kind_label,
)
from app.modules.supplier_supports.presentation.attachments_router import ViewResponse

router = APIRouter(
    dependencies=[
        Depends(
            require_permission(
                "cotizador", "apoyos", "aprobacion-apoyos-internos", "solicitudes-apoyos"
            )
        )
    ]
)
_service = Depends(Provide[ApplicationContainer.v1_container.internal_support_request_service])
_deletions = Depends(Provide[ApplicationContainer.v1_container.supplier_support_deletion_service])
_attachments = Depends(
    Provide[ApplicationContainer.v1_container.internal_support_request_attachment_service]
)
_principal = Depends(get_current_principal)

Status = Literal["pendiente", "aprobada", "rechazada"]
Decision = Literal["persistente", "unica_vez"]
Kind = Literal["jdh", "proveedor"]


ItemMode = Literal["margen", "precio"]


class RequestItemBody(BaseModel):
    """One SKU: ``margen`` asks ``requested_margin_pct``; ``precio`` (JDH only, 2026-12-16)
    asks ``requested_price``, per inventory unit and without IVA."""

    sku: str = Field(min_length=1, max_length=50)
    mode: ItemMode = "margen"
    # 0 ≤ margin < 1 for JDH; a supplier's minimum may be negative (-1 < margin).
    requested_margin_pct: Decimal | None = Field(default=None, gt=-1, lt=1)
    requested_price: Decimal | None = Field(default=None, gt=0)

    def asked(self) -> AskedItem:
        return AskedItem(
            self.sku,
            self.mode,
            margin_pct=self.requested_margin_pct,
            price=self.requested_price,
        )


class CreateRequestBody(BaseModel):
    """Ask a supported margin for SKUs of one supplier of the quotation's customer.

    ``kind``: ``jdh`` (default), an authorized margin under the product's optimal margin; or
    ``proveedor``, a supplier margin request: each line is covered by a % Margen Garantizado
    with the supplier's minimum, and the margin asked is a lower minimum (it may be negative).
    """

    version: int = Field(ge=1)
    kind: Kind = "jdh"
    supplier_code: str = Field(min_length=1, max_length=20)
    # The order's date; empty = today (Bogotá).
    requested_for: date | None = None
    agreed_with: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=1000)
    items: list[RequestItemBody] = Field(min_length=1, max_length=MAX_ITEMS)
    # The coordinator or director who decides it (``code`` of .../approvers); empty: BI.
    approver_code: str | None = Field(default=None, max_length=30)


class DirectRequestBody(BaseModel):
    """Ask an authorized margin by customer and SKU, from the requests panel (no quotation).
    Every SKU must be of one supplier and each margin lower than its current one."""

    customer_nit: str = Field(min_length=1, max_length=30)
    # The order's date; empty = today (Bogotá).
    requested_for: date | None = None
    agreed_with: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=1000)
    items: list[RequestItemBody] = Field(min_length=1, max_length=MAX_ITEMS)
    # The coordinator or director who decides it (``code`` of .../approvers); empty: BI.
    approver_code: str | None = Field(default=None, max_length=30)


class ApproverResponse(BaseModel):
    """A coordinator or director of the commercial master a request may be assigned to."""

    code: str
    name: str | None
    email: str | None
    # «Coordinador», «Director» or «Coordinador y Director», as the master writes it.
    role: str | None
    team: str | None
    # The administrators decide the requests assigned to this person, not them.
    admins_decide: bool


class ApproversResponse(BaseModel):
    items: list[ApproverResponse]
    # The coordinator of the customer's salesperson, when ``customer_nit`` was given and the
    # master has one; the form starts on them.
    suggested_code: str | None


class TargetMarginResponse(BaseModel):
    """The current margin of a SKU for a customer: the product's optimal margin on the
    customer's list. A request must ask less."""

    sku: str
    description: str | None
    supplier_code: str | None
    margin_field: str
    margin_label: str
    # Null when the product has no margin on that list (it cannot be requested).
    margin_pct: Decimal | None


class TargetMarginsResponse(BaseModel):
    customer_nit: str
    customer_name: str | None
    items: list[TargetMarginResponse]


class ApproveItemBody(BaseModel):
    """What is approved for one SKU: its margin, or its price for a SKU that asked a price."""

    sku: str = Field(min_length=1, max_length=50)
    # A supplier request may approve a negative minimum; the service checks each kind.
    approved_margin_pct: Decimal | None = Field(default=None, gt=-1, lt=1)
    approved_price: Decimal | None = Field(default=None, gt=0)

    def approved(self) -> AskedItem:
        if self.approved_price is not None:
            return AskedItem(self.sku, "precio", price=self.approved_price)
        if self.approved_margin_pct is None:
            raise InvalidInputError(f"Escribe el margen o el precio aprobado de {self.sku}")
        return AskedItem(self.sku, "margen", margin_pct=self.approved_margin_pct)


class ApproveBody(BaseModel):
    """``unica_vez``: no dates (the order's date is used) and a note is required. The SKUs
    left out are not approved."""

    version: int = Field(ge=1)
    decision: Decision
    valid_from: date | None = None
    valid_to: date | None = None
    note: str | None = Field(default=None, max_length=1000)
    items: list[ApproveItemBody] = Field(min_length=1, max_length=MAX_ITEMS)


class RejectBody(BaseModel):
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)


class RequestItemResponse(BaseModel):
    sku: str
    description: str | None
    unit: str | None
    cost: Decimal | None
    quoted_price: Decimal | None
    # Margin the quoted price leaves (with the supports in force).
    margin_pct: Decimal | None
    # Minimum of the product or the rule on that line.
    min_margin_pct: Decimal | None
    # The product's current (optimal) margin for the customer when it was asked; in a
    # supplier request, the supplier's minimum in force (the margin asked is under it).
    target_margin_pct: Decimal | None = None
    # ``margen`` or ``precio`` (2026-12-16).
    mode: ItemMode = "margen"
    # A price item: the margin its price leaves over the cost, null without a cost.
    requested_margin_pct: Decimal | None
    # A price item: the price asked, per inventory unit and without IVA.
    requested_price: Decimal | None = None
    # Null when that SKU was not approved.
    approved_margin_pct: Decimal | None
    approved_price: Decimal | None = None
    # The support created for it.
    support_id: UUID | None
    # A supplier request: the % Margen Garantizado it lowers.
    base_support_id: UUID | None = None


class InternalRequestResponse(BaseModel):
    id: UUID
    number: int
    status: Status
    decision: Decision | None
    kind: Kind = "jdh"
    # «Excepción margen mínimo autorizado JDH» or «Solicitud de margen proveedor {proveedor}».
    kind_label: str = ""
    quotation_id: UUID | None
    quotation_label: str | None
    customer_nit: str
    customer_name: str | None
    supplier_code: str
    supplier_name: str | None
    requested_for: date
    agreed_with: str
    reason: str
    requested_by: str
    # Who asked: nobody approves their own request (the UI hides the approve button).
    requested_by_id: UUID
    created_at: datetime
    version: int
    valid_from: date | None
    valid_to: date | None
    decided_by: str | None
    decided_at: datetime | None
    decision_reason: str | None
    items: list[RequestItemResponse]
    # Documents a reviewer attached to back the decision; list them with .../attachments.
    attachments_count: int = 0
    # Who it is assigned to (null: BI decides, as before 2026-12-16).
    approver: ApproverResponse | None = None
    # Whether the caller may approve or reject it now (pending, not their own).
    can_decide: bool = False


class InternalRequestPageResponse(BaseModel):
    items: list[InternalRequestResponse]
    total: int
    page: int
    size: int


def _approver(approver: Approver) -> ApproverResponse:
    return ApproverResponse(
        code=approver.code,
        name=approver.name,
        email=approver.email,
        role=approver.role,
        team=approver.team,
        admins_decide=approver.admins_decide,
    )


def _response(request: InternalRequest, can_decide: bool = False) -> InternalRequestResponse:
    return InternalRequestResponse(
        id=request.id,
        number=request.number,
        status=request.status,  # type: ignore[arg-type]
        decision=request.decision,  # type: ignore[arg-type]
        kind=request.kind,  # type: ignore[arg-type]
        kind_label=kind_label(request.kind, request.supplier_name, request.supplier_code),
        quotation_id=request.quotation_id,
        quotation_label=request.quotation_label,
        customer_nit=request.customer_nit,
        customer_name=request.customer_name,
        supplier_code=request.supplier_code,
        supplier_name=request.supplier_name,
        requested_for=request.requested_for,
        agreed_with=request.agreed_with,
        reason=request.reason,
        requested_by=request.requested_by,
        requested_by_id=request.requested_by_id,
        created_at=request.created_at,
        version=request.version,
        valid_from=request.valid_from,
        valid_to=request.valid_to,
        decided_by=request.decided_by,
        decided_at=request.decided_at,
        decision_reason=request.decision_reason,
        items=[
            RequestItemResponse(
                sku=item.sku,
                description=item.description,
                unit=item.unit,
                cost=item.cost,
                quoted_price=item.quoted_price,
                margin_pct=item.margin_pct,
                min_margin_pct=item.min_margin_pct,
                target_margin_pct=item.target_margin_pct,
                mode=item.mode,  # type: ignore[arg-type]
                requested_margin_pct=item.requested_margin_pct,
                requested_price=item.requested_price,
                approved_margin_pct=item.approved_margin_pct,
                approved_price=item.approved_price,
                support_id=item.support_id,
                base_support_id=item.base_support_id,
            )
            for item in request.items
        ],
        attachments_count=request.attachments_count,
        approver=_approver(request.approver) if request.approver else None,
        can_decide=can_decide,
    )


@router.post(
    "/quotations/{quotation_id}/support-requests",
    response_model=InternalRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ask an internal support from a customer quotation",
)
@inject
async def create_request(
    quotation_id: UUID,
    body: CreateRequestBody,
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestResponse:
    """One customer and SKUs of one supplier of the quotation, with the margin asked.
    ``kind=proveedor`` asks the supplier a lower minimum on a % Margen Garantizado line;
    approving copies that support for this customer with the minimum approved. 409 when the
    quotation changed or a SKU is already pending for it."""

    return _response(
        await service.create(
            principal,
            quotation_id,
            kind=body.kind,
            version=body.version,
            supplier_code=body.supplier_code,
            requested_for=body.requested_for,
            agreed_with=body.agreed_with,
            reason=body.reason,
            items=[item.asked() for item in body.items],
            approver_code=body.approver_code,
        )
    )


@router.get(
    "/internal-support-requests/approvers",
    response_model=ApproversResponse,
    summary="Coordinators and directors a margin request may be assigned to",
)
@inject
async def list_approvers(
    customer_nit: str | None = Query(default=None, max_length=30),
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> ApproversResponse:
    """The commercial master's directors (``Director`` or ``Coordinador y Director``) with a
    corporate e-mail, by name; coordinators do not approve (2026-12-16). With ``customer_nit``,
    ``suggested_code`` is the coordinator of the customer's salesperson when they are also a
    director (null otherwise). 503 when the warehouse does not answer."""

    items, suggested = await service.approver_options(principal, customer_nit)
    return ApproversResponse(items=[_approver(item) for item in items], suggested_code=suggested)


@router.get(
    "/internal-support-requests/target-margins",
    response_model=TargetMarginsResponse,
    summary="Current margin of SKUs for a customer, to ask a lower one",
)
@inject
async def target_margins(
    customer_nit: str = Query(min_length=1, max_length=30),
    sku: list[str] = Query(min_length=1, max_length=MAX_ITEMS),  # noqa: B008
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> TargetMarginsResponse:
    """The product's optimal margin on the customer's margin list (Market Apartadó, Masivo
    food, Mayoristas or Food service), the one an authorized margin must be under. Unknown
    SKUs are left out; 422 for an unknown customer."""

    nit, name, found = await service.targets(principal, customer_nit, sku)
    return TargetMarginsResponse(
        customer_nit=nit,
        customer_name=name,
        items=[
            TargetMarginResponse(
                sku=item.sku,
                description=item.description,
                supplier_code=item.commercial_supplier_code,
                margin_field=item.margin_field,
                margin_label=MARGIN_LABELS.get(item.margin_field, item.margin_field),
                margin_pct=item.margin_pct,
            )
            for item in found
        ],
    )


@router.post(
    "/internal-support-requests",
    response_model=InternalRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ask an authorized margin by customer and SKU (requests panel)",
)
@inject
async def create_direct_request(
    body: DirectRequestBody,
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestResponse:
    """No quotation: one customer and SKUs of one supplier, each with a margin lower than its
    current one (422 otherwise). Approving creates the margin exception, as from a quotation.
    409 when a SKU is already pending for that customer."""

    return _response(
        await service.create_direct(
            principal,
            customer_nit=body.customer_nit,
            requested_for=body.requested_for,
            agreed_with=body.agreed_with,
            reason=body.reason,
            items=[item.asked() for item in body.items],
            approver_code=body.approver_code,
        )
    )


@router.get(
    "/internal-support-requests",
    response_model=InternalRequestPageResponse,
    summary="Internal support requests",
)
@inject
async def list_requests(
    mine: bool = Query(default=False, description="Only the caller's own requests"),
    assigned: bool = Query(
        default=False, description="Only the requests assigned to the caller to decide"
    ),
    status_: Annotated[Status | None, Query(alias="status")] = None,
    q: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestPageResponse:
    """Newest first. ``assigned``: the requests assigned to the caller (a coordinator or
    director of the commercial master; 403 for anyone else). Without ``mine`` or ``assigned``
    only reviewers may list (every request). ``can_decide`` says which ones the caller may
    approve or reject."""

    items, total = await service.search(
        principal, mine=mine, assigned=assigned, status=status_, q=q, page=page, size=size
    )
    decidable = await service.decidable(principal, items)
    return InternalRequestPageResponse(
        items=[_response(item, item.id in decidable) for item in items],
        total=total,
        page=page,
        size=size,
    )


@router.get(
    "/internal-support-requests/{request_id}",
    response_model=InternalRequestResponse,
    summary="One internal support request",
)
@inject
async def get_request(
    request_id: UUID,
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestResponse:
    """Its author, whoever it is assigned to, or a reviewer."""

    request = await service.get(principal, request_id)
    return _response(request, request.id in await service.decidable(principal, [request]))


@router.post(
    "/internal-support-requests/{request_id}/approve",
    response_model=InternalRequestResponse,
    summary="Approve an internal support request",
)
@inject
async def approve_request(
    request_id: UUID,
    body: ApproveBody,
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestResponse:
    """For good (with a validity) or once (the order's date); creates one support
    ``excepcion_margen`` per approved SKU. 409 when it changed; 403 without permission."""

    return _response(
        await service.approve(
            principal,
            request_id,
            version=body.version,
            decision=body.decision,
            valid_from=body.valid_from,
            valid_to=body.valid_to,
            note=body.note,
            items=[item.approved() for item in body.items],
        )
    )


class DeleteInternalBody(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=500)


class DeletedInternalResponse(BaseModel):
    deleted: int


@router.post(
    "/internal-support-requests/delete",
    response_model=DeletedInternalResponse,
    summary="Delete internal support requests for good",
)
@inject
async def delete_internal_requests(
    body: DeleteInternalBody,
    principal: Principal = _principal,
    deletions: SupportDeletionService = _deletions,
) -> DeletedInternalResponse:
    """Delete internal support requests (pending or decided) with their items; a support an
    approval created stays, without the link. All or none; 404 when one does not exist. Only
    the leader of the supports' area (BI) and the platform administrators (2026-11-23)."""

    return DeletedInternalResponse(
        deleted=await deletions.delete_internal_requests(principal, body.ids)
    )


@router.post(
    "/internal-support-requests/{request_id}/reject",
    response_model=InternalRequestResponse,
    summary="Reject an internal support request",
)
@inject
async def reject_request(
    request_id: UUID,
    body: RejectBody,
    principal: Principal = _principal,
    service: InternalRequestService = _service,
) -> InternalRequestResponse:
    """With a reason. 409 when it changed; 403 without permission."""

    return _response(
        await service.reject(principal, request_id, version=body.version, reason=body.reason)
    )


class RequestAttachmentResponse(BaseModel):
    """A document backing the decision on an internal support request."""

    document_id: UUID
    name: str
    original_filename: str
    extension: str
    content_type: str
    size_bytes: int
    uploaded_by: str
    uploaded_at: datetime
    linked_by: str
    linked_at: datetime


def _attachment(item: RequestAttachment) -> RequestAttachmentResponse:
    return RequestAttachmentResponse.model_validate(item, from_attributes=True)


@router.post(
    "/internal-support-requests/{request_id}/attachments",
    response_model=list[RequestAttachmentResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Attach the proof of the decision to an internal support request",
    description=(
        "multipart/form-data. `files`: one or more files (screenshots, PDFs, e-mails...), "
        "stored in the supports folder of the document manager; `description` is optional. "
        "Optional for the decision, on the request only. Pending or decided requests."
    ),
)
@inject
async def attach_to_request(
    request_id: UUID,
    files: list[UploadFile] = File(default=[]),  # noqa: B008
    description: str | None = Form(default=None, max_length=1000),
    principal: Principal = _principal,
    service: InternalRequestAttachmentService = _attachments,
) -> list[RequestAttachmentResponse]:
    """Only whoever decides internal requests (403 otherwise; 404 when the caller cannot read
    the request). Everything or nothing."""

    # One byte over the limit is enough for the document manager to reject the file.
    uploads = [
        FileUpload(file.filename, await file.read(service.max_file_bytes + 1)) for file in files
    ]
    created = await service.attach(principal, request_id, uploads, description=description)
    return [_attachment(item) for item in created]


@router.get(
    "/internal-support-requests/{request_id}/attachments",
    response_model=list[RequestAttachmentResponse],
    summary="Documents backing the decision on an internal support request",
)
@inject
async def list_request_attachments(
    request_id: UUID,
    principal: Principal = _principal,
    service: InternalRequestAttachmentService = _attachments,
) -> list[RequestAttachmentResponse]:
    """Its author or a reviewer; open one with ``.../{document_id}/view``."""

    return [_attachment(item) for item in await service.list(principal, request_id)]


@router.get(
    "/internal-support-requests/{request_id}/attachments/{document_id}/view",
    response_model=ViewResponse,
    summary="Open a document of an internal support request",
)
@inject
async def view_request_attachment(
    request_id: UUID,
    document_id: UUID,
    download: bool = Query(default=False, description="Save the file instead of displaying it"),
    principal: Principal = _principal,
    service: InternalRequestAttachmentService = _attachments,
) -> ViewResponse:
    """A short-lived signed link to display the document (or save it, with ``download``). Its
    author or a reviewer; the document has to be linked to that request."""

    attachment, link = await service.view(principal, request_id, document_id, download=download)
    return ViewResponse(
        url=link.url,
        filename=link.filename,
        name=attachment.name,
        content_type=attachment.content_type,
        extension=attachment.extension,
        size_bytes=attachment.size_bytes,
        inline=not download,
        expires_in=link.expires_in,
    )


@router.delete(
    "/internal-support-requests/{request_id}/attachments/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a document from an internal support request",
)
@inject
async def remove_request_attachment(
    request_id: UUID,
    document_id: UUID,
    principal: Principal = _principal,
    service: InternalRequestAttachmentService = _attachments,
) -> Response:
    """Only whoever decides internal requests. The file is deleted from the document manager
    unless a support or another request still holds it."""

    await service.remove(principal, request_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
