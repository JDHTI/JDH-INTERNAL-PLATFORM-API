"""Public PQRSF form, the intranet (internal) form and protected administrator endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from dependency_injector.wiring import Provide, inject
from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile, status
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from app.app_container import ApplicationContainer
from app.core.errors import InvalidInputError
from app.modules.identity.domain.principal import Principal
from app.modules.identity.infrastructure.models import UserModel
from app.modules.identity.presentation.principal import get_current_principal
from app.modules.identity.presentation.router import require_admin
from app.modules.pqrsf.application.service import PqrsfService
from app.modules.pqrsf.domain.entities import (
    CHANNEL_INTERNAL,
    CHANNEL_PUBLIC,
    AreaRef,
    Cause,
    CreateResult,
    ImageUpload,
    PqrsfFilters,
    PqrsfPage,
    PqrsfRequest,
    ProductInput,
    RequestType,
    Subject,
)
from app.modules.sites.domain.entities import Site

public_router = APIRouter(prefix="/public/pqrsf")
admin_router = APIRouter(prefix="/pqrsf")
# The intranet form: any signed-in collaborator, without the PQRSF module.
internal_router = APIRouter(prefix="/pqrsf")
_service = Depends(Provide[ApplicationContainer.v1_container.pqrsf_service])
_principal = Depends(get_current_principal)


class RequestTypeResponse(BaseModel):
    """Public type catalog item."""

    id: UUID
    code: str
    name: str
    allows_document_request: bool
    allows_attachments: bool
    # ``acknowledge``: a suggestion or compliment, answered with thanks and no case.
    handling: Literal["case", "acknowledge"] = "case"
    # One short line to show under the option, always visible (at most 120 characters).
    description: str | None = None
    # Whether the form asks for the area (and sends ``dependency_id``).
    asks_area: bool = False


class CauseResponse(BaseModel):
    """A cause the requester can pick once a subject is chosen."""

    id: UUID
    code: str
    name: str
    description: str | None
    # "Otro": the description becomes required.
    is_other: bool
    # Whether the form shows the product lines, and whether at least one is required.
    allows_product: bool
    requires_product: bool
    # The product lines must carry their expiry date (otherwise it is optional).
    requires_expiry: bool = False
    # The area that attends it: the form lists the cause under this area.
    dependency_id: UUID | None = None


class SubjectResponse(BaseModel):
    """A subject of the public form, with the causes to pick from (may be none)."""

    id: UUID
    code: str
    name: str
    description: str | None
    # Codes of the request types that offer it.
    request_type_codes: list[str]
    # Area it is filed under when it has no causes (the cause decides the case's area).
    dependency_id: UUID | None = None
    # Every area the subject shows under: its own and those of its causes.
    dependency_ids: list[UUID] = []
    is_other: bool
    causes: list[CauseResponse]


class PublicDependencyResponse(BaseModel):
    """An area the form lets the requester narrow the subjects by."""

    id: UUID
    code: str
    name: str
    # A request this area attends names its responsible (a sales executive).
    asks_responsible: bool = False


class SupplierOptionResponse(BaseModel):
    """A legal supplier the internal form offers as the supplier involved."""

    nit: str
    name: str
    city: str | None = None


class ExecutiveResponse(BaseModel):
    """A sales executive the requester can pick as the responsible (no email exposed)."""

    code: str
    name: str


class ProductOptionResponse(BaseModel):
    """A product found by reference or name; its supplier is never exposed publicly."""

    sku: str
    description: str | None


class LotRequest(BaseModel):
    """One lot of a product: the expiry date is optional unless the cause needs it."""

    lot: str = Field(min_length=1, max_length=60)
    expiry_date: date | None = None
    affected_quantity: int = Field(ge=1, le=1_000_000)


class ProductLineRequest(BaseModel):
    """A product of a complaint or claim, sent as JSON inside the form.

    A product delivered from several lots sends ``lots``; a single lot may still come as
    ``lot``, ``expiry_date`` and ``affected_quantity`` on the line.
    """

    invoice_number: str = Field(min_length=1, max_length=40)
    sku: str = Field(min_length=1, max_length=40)
    lot: str | None = Field(default=None, min_length=1, max_length=60)
    expiry_date: date | None = None
    affected_quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    lots: list[LotRequest] = Field(default=[], max_length=20)

    @model_validator(mode="after")
    def _one_shape(self) -> ProductLineRequest:
        if self.lots and (self.lot or self.expiry_date or self.affected_quantity):
            raise ValueError("Send the lots in «lots» or one lot on the line, not both")
        if not self.lots and (self.lot is None or self.affected_quantity is None):
            raise ValueError("Every product needs at least one lot with its quantity")
        return self

    def rows(self) -> list[ProductInput]:
        """One product input per lot."""

        lots = self.lots or [
            LotRequest(
                lot=self.lot or "",
                expiry_date=self.expiry_date,
                affected_quantity=self.affected_quantity or 0,
            )
        ]
        return [
            ProductInput(
                invoice_number=self.invoice_number,
                sku=self.sku,
                lot=lot.lot,
                expiry_date=lot.expiry_date,
                affected_quantity=lot.affected_quantity,
            )
            for lot in lots
        ]


_PRODUCT_LINES = TypeAdapter(list[ProductLineRequest])


class ClassificationRefResponse(BaseModel):
    """Subject or cause picked by the requester."""

    id: UUID
    code: str
    name: str


class ClaimedProductResponse(BaseModel):
    """A product line as the requester sent it, with the master data seen then."""

    invoice_number: str
    sku: str
    description: str | None
    supplier_code: str | None
    supplier_name: str | None
    lot: str
    expiry_date: date | None
    affected_quantity: int


class PqrsfSiteResponse(BaseModel):
    """Public site catalog item."""

    id: UUID
    code: str
    name: str


class DocumentOptionResponse(BaseModel):
    """A document the customer can ask for."""

    id: UUID
    name: str
    # A certificate answers it at once by email: no case and no waiting.
    automatic: bool = False


class DocumentCategoryResponse(BaseModel):
    """A group of documents offered together."""

    id: UUID
    code: str
    name: str
    documents: list[DocumentOptionResponse]


class PqrsfCatalogResponse(BaseModel):
    """Catalog payload used by the isolated public form."""

    request_types: list[RequestTypeResponse]
    sites: list[PqrsfSiteResponse]
    document_categories: list[DocumentCategoryResponse]
    # Subjects with their causes; each lists the request types that offer it.
    subjects: list[SubjectResponse] = []
    # Active areas the requester can pick (and filter the subjects by).
    dependencies: list[PublicDependencyResponse] = []
    limits: AttachmentLimitsResponse | None = None
    # The data-treatment policy the requester accepts before sending.
    data_policy_url: str | None = None


class AttachmentLimitsResponse(BaseModel):
    """Evidence the public form accepts, so the interface can warn before sending."""

    max_images: int
    max_image_mb: int
    max_total_image_mb: int
    image_extensions: list[str]
    max_videos: int
    max_video_mb: int
    video_extensions: list[str]


class PqrsfReceiptResponse(BaseModel):
    """Minimal public acknowledgement."""

    id: UUID
    reference: str
    # Consecutive the customer can quote (P26AC0012); null if the case
    # could not be opened at submission time.
    tracking_code: str | None = None
    # ``feedback`` for a suggestion or compliment: no case and no consecutive, only thanks.
    handled_as: Literal["case", "feedback", "documents"] = "case"
    # With `documents` (and on a mixed request) the certificates already sent to the email.
    delivered_documents: list[str] = []
    created_at: datetime


class OpenCaseResponse(BaseModel):
    """Consecutive of the case opened for a request."""

    tracking_code: str


class PqrsfRequestResponse(BaseModel):
    """Full administrator request representation."""

    id: UUID
    reference: str
    request_type: RequestTypeResponse
    site: PqrsfSiteResponse
    full_name: str
    business_name: str
    nit: str
    address: str
    department: str
    city: str
    email: EmailStr
    subject: str | None
    description: str | None
    document_request: bool
    selected_subject: ClassificationRefResponse | None = None
    selected_cause: ClassificationRefResponse | None = None
    products: list[ClaimedProductResponse] = []
    pickup_order_requested: Literal["yes", "no", "unknown"] | None = None
    pickup_order_number: str | None = None
    # When the order with the products was delivered.
    delivery_date: date | None = None
    # Area the requester picked on the form.
    selected_area: ClassificationRefResponse | None = None
    # ``public`` or ``internal`` form; the responsible picked; when the policy was accepted.
    channel: Literal["public", "internal"] = "public"
    responsible_name: str | None = None
    data_policy_accepted_at: datetime | None = None
    # The supplier involved, named on the internal form.
    supplier_nit: str | None = None
    supplier_name: str | None = None
    attachments: list[PqrsfAttachmentResponse]
    created_at: datetime
    updated_at: datetime


class PqrsfAttachmentResponse(BaseModel):
    """Administrator attachment metadata without the private storage key."""

    id: UUID
    original_filename: str
    extension: str
    content_type: str
    size_bytes: int
    checksum_sha256: str
    created_at: datetime


PqrsfRequestResponse.model_rebuild()


class PqrsfPageResponse(BaseModel):
    """Administrator page response."""

    items: list[PqrsfRequestResponse]
    total: int
    page: int
    size: int


def _type(value: RequestType) -> RequestTypeResponse:
    return RequestTypeResponse.model_validate(value, from_attributes=True)


def _site(value: Site) -> PqrsfSiteResponse:
    return PqrsfSiteResponse.model_validate(value, from_attributes=True)


def _ref(value: Subject | Cause | AreaRef | None) -> ClassificationRefResponse | None:
    if value is None:
        return None
    return ClassificationRefResponse(id=value.id, code=value.code, name=value.name)


def _subject(value: Subject) -> SubjectResponse:
    return SubjectResponse(
        id=value.id,
        code=value.code,
        name=value.name,
        description=value.description,
        request_type_codes=list(value.request_type_codes),
        dependency_id=value.dependency_id,
        dependency_ids=list(
            dict.fromkeys(
                area
                for area in (value.dependency_id, *(c.dependency_id for c in value.causes))
                if area is not None
            )
        ),
        is_other=value.is_other,
        causes=[
            CauseResponse.model_validate(cause, from_attributes=True) for cause in value.causes
        ],
    )


def _product_lines(value: str | None) -> list[ProductInput]:
    """Parse the JSON array of products sent in the multipart form: one input per lot."""

    if value is None or not value.strip():
        return []
    try:
        lines = _PRODUCT_LINES.validate_json(value)
    except ValidationError as exc:
        raise InvalidInputError(
            "Los productos deben ser una lista con número de factura, referencia y sus lotes "
            "(lote, fecha de vencimiento AAAA-MM-DD opcional y cantidad afectada mayor que cero)"
        ) from exc
    return [row for line in lines for row in line.rows()]


def _request(value: PqrsfRequest) -> PqrsfRequestResponse:
    return PqrsfRequestResponse(
        id=value.id,
        reference=value.reference,
        request_type=_type(value.request_type),
        site=_site(value.site),
        full_name=value.full_name,
        business_name=value.business_name,
        nit=value.nit,
        address=value.address,
        department=value.department,
        city=value.city,
        email=value.email,
        subject=value.subject,
        description=value.description,
        document_request=value.document_request,
        selected_subject=_ref(value.subject_ref),
        selected_cause=_ref(value.cause_ref),
        products=[
            ClaimedProductResponse.model_validate(product, from_attributes=True)
            for product in value.products
        ],
        pickup_order_requested=value.pickup_order_requested,
        pickup_order_number=value.pickup_order_number,
        delivery_date=value.delivery_date,
        selected_area=_ref(value.area),
        channel=value.channel,
        responsible_name=value.responsible.name if value.responsible else None,
        data_policy_accepted_at=value.data_policy_accepted_at,
        supplier_nit=value.supplier_nit,
        supplier_name=value.supplier_name,
        attachments=[
            PqrsfAttachmentResponse.model_validate(attachment, from_attributes=True)
            for attachment in value.attachments
        ],
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


async def _catalog(service: PqrsfService, channel: str) -> PqrsfCatalogResponse:
    request_types, sites, categories = await service.catalog(channel)
    return PqrsfCatalogResponse(
        request_types=[_type(value) for value in request_types],
        sites=[_site(value) for value in sites],
        document_categories=[
            DocumentCategoryResponse.model_validate(value, from_attributes=True)
            for value in categories
        ],
        subjects=[_subject(value) for value in await service.subjects()],
        dependencies=[
            PublicDependencyResponse(
                id=value.id,
                code=value.code,
                name=value.name,
                asks_responsible=value.asks_responsible,
            )
            for value in await service.areas()
        ],
        limits=AttachmentLimitsResponse(
            max_images=service.max_attachments,
            max_image_mb=service.max_attachment_bytes // (1024 * 1024),
            max_total_image_mb=service.max_total_attachment_bytes // (1024 * 1024),
            image_extensions=["jpg", "jpeg", "png", "webp"],
            max_videos=service.max_videos,
            max_video_mb=service.max_video_bytes // (1024 * 1024),
            video_extensions=["mp4", "mov", "webm"],
        ),
        data_policy_url=service.data_policy_url or None,
    )


@public_router.get(
    "/catalogs",
    response_model=PqrsfCatalogResponse,
    summary="Public PQRSF catalogs",
)
@inject
async def public_catalog(service: PqrsfService = _service) -> PqrsfCatalogResponse:
    """Return active types, sites, document categories and subjects for the public form."""

    return await _catalog(service, CHANNEL_PUBLIC)


@public_router.get(
    "/executives",
    response_model=list[ExecutiveResponse],
    summary="Sales executives a request for Comercial picks as responsible",
)
@inject
async def list_executives(service: PqrsfService = _service) -> list[ExecutiveResponse]:
    """Active sales executives with a corporate email, by name (no email exposed)."""

    return [
        ExecutiveResponse(code=value.code, name=value.name)
        for value in await service.list_executives()
    ]


@public_router.get(
    "/products",
    response_model=list[ProductOptionResponse],
    summary="Search products for the public form",
)
@inject
async def search_public_products(
    q: str = Query(min_length=2, max_length=60),
    limit: int = Query(default=10, ge=1, le=20),
    service: PqrsfService = _service,
) -> list[ProductOptionResponse]:
    """Find active products by JDH reference (exact) or by part of their name."""

    return [
        ProductOptionResponse(sku=value.sku, description=value.description)
        for value in await service.search_products(q, limit)
    ]


@dataclass
class _FormFields:
    """The fields both forms send; the public one adds who writes (name and email)."""

    request_type_id: UUID
    site_id: UUID
    business_name: str
    nit: str
    address: str
    department: str
    city: str
    subject: str | None
    description: str | None
    document_request: bool
    document_category_id: UUID | None
    document_type_ids: list[UUID]
    document_other: str | None
    subject_id: UUID | None
    cause_id: UUID | None
    products: str | None
    pickup_order_requested: Literal["yes", "no", "unknown"] | None
    pickup_order_number: str | None
    delivery_date: date | None
    dependency_id: UUID | None
    responsible_code: str | None
    accepts_data_policy: bool
    supplier_nit: str | None
    supplier_name: str | None
    images: list[UploadFile]
    videos: list[UploadFile]


def _form_fields(
    request_type_id: UUID = Form(...),  # noqa: B008
    site_id: UUID = Form(...),  # noqa: B008
    business_name: str = Form(...),  # noqa: B008
    nit: str = Form(...),  # noqa: B008
    address: str = Form(...),  # noqa: B008
    department: str = Form(...),  # noqa: B008
    city: str = Form(...),  # noqa: B008
    subject: str | None = Form(default=None),  # noqa: B008
    description: str | None = Form(default=None),  # noqa: B008
    document_request: bool = Form(default=False),  # noqa: B008
    document_category_id: UUID | None = Form(default=None),  # noqa: B008
    document_type_ids: list[UUID] = Form(default=[]),  # noqa: B008
    document_other: str | None = Form(default=None),  # noqa: B008
    subject_id: UUID | None = Form(default=None),  # noqa: B008
    cause_id: UUID | None = Form(default=None),  # noqa: B008
    products: str | None = Form(default=None),  # noqa: B008
    pickup_order_requested: Literal["yes", "no", "unknown"] | None = Form(default=None),  # noqa: B008
    pickup_order_number: str | None = Form(default=None, max_length=40),  # noqa: B008
    delivery_date: date | None = Form(default=None),  # noqa: B008
    dependency_id: UUID | None = Form(default=None),  # noqa: B008
    responsible_code: str | None = Form(default=None, max_length=40),  # noqa: B008
    accepts_data_policy: bool = Form(default=False),  # noqa: B008
    supplier_nit: str | None = Form(default=None, max_length=30),  # noqa: B008
    supplier_name: str | None = Form(default=None, max_length=300),  # noqa: B008
    images: list[UploadFile] = File(default=[]),  # noqa: B008
    videos: list[UploadFile] = File(default=[]),  # noqa: B008
) -> _FormFields:
    """Collect the multipart fields shared by the public and the internal form."""

    return _FormFields(**{k: v for k, v in locals().items()})


_FORM = Depends(_form_fields)


async def _submit(
    service: PqrsfService,
    form: _FormFields,
    *,
    full_name: str,
    email: str,
    idempotency_key: str,
    channel: str,
    submitted_by: UUID | None = None,
) -> PqrsfReceiptResponse:
    product_lines = _product_lines(form.products)
    values = {
        "channel": channel,
        "request_type_id": str(form.request_type_id),
        "site_id": str(form.site_id),
        "full_name": full_name,
        "business_name": form.business_name,
        "nit": form.nit,
        "address": form.address,
        "department": form.department,
        "city": form.city,
        "email": email,
        "subject": form.subject,
        "description": form.description,
        "document_request": form.document_request,
        "document_category_id": str(form.document_category_id)
        if form.document_category_id
        else None,
        "document_type_ids": sorted(str(value) for value in form.document_type_ids),
        "document_other": form.document_other,
        "subject_id": str(form.subject_id) if form.subject_id else None,
        "cause_id": str(form.cause_id) if form.cause_id else None,
        "products": [line.__dict__ for line in product_lines],
        "pickup_order_requested": form.pickup_order_requested,
        "pickup_order_number": form.pickup_order_number,
        "delivery_date": form.delivery_date.isoformat() if form.delivery_date else None,
        "dependency_id": str(form.dependency_id) if form.dependency_id else None,
        "responsible_code": form.responsible_code,
        "accepts_data_policy": form.accepts_data_policy,
        "supplier_nit": form.supplier_nit,
        "supplier_name": form.supplier_name,
    }
    result = await service.create_request(
        request_type_id=form.request_type_id,
        site_id=form.site_id,
        full_name=full_name,
        business_name=form.business_name,
        nit=form.nit,
        address=form.address,
        department=form.department,
        city=form.city,
        email=email,
        subject=form.subject,
        description=form.description,
        document_request=form.document_request,
        document_category_id=form.document_category_id,
        document_type_ids=form.document_type_ids,
        document_other=form.document_other,
        subject_id=form.subject_id,
        cause_id=form.cause_id,
        products=product_lines,
        pickup_order_requested=form.pickup_order_requested,
        pickup_order_number=form.pickup_order_number,
        delivery_date=form.delivery_date,
        area_id=form.dependency_id,
        accepts_data_policy=form.accepts_data_policy,
        responsible_code=form.responsible_code,
        channel=channel,
        submitted_by_user_id=submitted_by,
        supplier_nit=form.supplier_nit,
        supplier_name=form.supplier_name,
        idempotency_key=idempotency_key,
        idempotency_payload=values,
        images=[
            ImageUpload(
                filename=image.filename,
                content_type=image.content_type,
                content=await image.read(service.max_attachment_bytes + 1),
            )
            for image in form.images
        ],
        videos=[
            ImageUpload(
                filename=video.filename,
                content_type=video.content_type,
                content=await video.read(service.max_video_bytes + 1),
            )
            for video in form.videos
        ],
    )
    return _receipt(result)


@public_router.post(
    "/requests",
    response_model=PqrsfReceiptResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a public PQRSF request",
    # Limits (per address, global, size, CAPTCHA) are enforced before the body is read by
    # PublicIntakeGuard, see app/core/public_guard.py.
)
@inject
async def create_public_request(
    full_name: str = Form(...),  # noqa: B008
    email: EmailStr = Form(...),  # noqa: B008
    form: _FormFields = _FORM,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    service: PqrsfService = _service,
) -> PqrsfReceiptResponse:
    """Create a request without requiring an Entra session.

    The endpoint accepts multipart form fields and optional images and videos. ``products`` is a
    JSON array of products, each with its lots (see ``ProductLineRequest``).
    ``accepts_data_policy`` must be true; ``responsible_code`` is a code of
    ``GET /public/pqrsf/executives`` where the area asks for a responsible.
    """

    return await _submit(
        service,
        form,
        full_name=full_name,
        email=str(email),
        idempotency_key=idempotency_key,
        channel=CHANNEL_PUBLIC,
    )


@internal_router.get(
    "/internal-requests/catalog",
    response_model=PqrsfCatalogResponse,
    summary="Catalog of the intranet form",
)
@inject
async def internal_catalog(
    _: Principal = _principal, service: PqrsfService = _service
) -> PqrsfCatalogResponse:
    """The public catalog with the internal request types (producto o servicio no conforme)."""

    return await _catalog(service, CHANNEL_INTERNAL)


@internal_router.get(
    "/internal-requests/suppliers",
    response_model=list[SupplierOptionResponse],
    summary="Search the supplier involved in an internal request",
)
@inject
async def search_internal_suppliers(
    q: str = Query(min_length=2, max_length=100),
    limit: int = Query(default=10, ge=1, le=20),
    _: Principal = _principal,
    service: PqrsfService = _service,
) -> list[SupplierOptionResponse]:
    """Active legal suppliers whose NIT is the text or whose legal name contains it."""

    return [
        SupplierOptionResponse(nit=value.nit, name=value.name, city=value.city)
        for value in await service.search_suppliers(q, limit)
    ]


@internal_router.post(
    "/internal-requests",
    response_model=PqrsfReceiptResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a request from the intranet form",
)
@inject
async def create_internal_request(
    form: _FormFields = _FORM,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    principal: Principal = _principal,
    service: PqrsfService = _service,
) -> PqrsfReceiptResponse:
    """Create an internal request (producto o servicio no conforme) as the signed-in person.

    Any signed-in collaborator may report; the name and email come from the session, so the
    form does not ask for them. The rest is the public form's.
    """

    if "@" not in principal.email:
        raise InvalidInputError("Tu cuenta no tiene correo: no se puede registrar la solicitud")
    return await _submit(
        service,
        form,
        full_name=principal.display_name or principal.email,
        email=principal.email,
        idempotency_key=idempotency_key,
        channel=CHANNEL_INTERNAL,
        submitted_by=principal.user_id,
    )


def _receipt(result: CreateResult) -> PqrsfReceiptResponse:
    return PqrsfReceiptResponse(
        id=result.request.id,
        reference=result.request.reference,
        tracking_code=result.tracking_code,
        handled_as=result.handled_as if result.handled_as in ("feedback", "documents") else "case",
        delivered_documents=result.delivered,
        created_at=result.request.created_at,
    )


@admin_router.get("/requests", response_model=PqrsfPageResponse, summary="List PQRSF requests")
@inject
async def list_requests(
    request_type_id: UUID | None = None,
    site_id: UUID | None = None,
    reference: str | None = Query(default=None, max_length=50),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    _: UserModel = Depends(require_admin),  # noqa: B008
    service: PqrsfService = _service,
) -> PqrsfPageResponse:
    """List requests for administrators."""

    result = await service.list_requests(
        PqrsfFilters(request_type_id=request_type_id, site_id=site_id, reference=reference),
        page,
        size,
    )
    return _page(result)


@admin_router.get(
    "/requests/{request_id}", response_model=PqrsfRequestResponse, summary="Get PQRSF request"
)
@inject
async def get_request(
    request_id: UUID,
    _: UserModel = Depends(require_admin),  # noqa: B008
    service: PqrsfService = _service,
) -> PqrsfRequestResponse:
    """Return a request to an administrator."""

    return _request(await service.get_request(request_id))


@admin_router.post(
    "/requests/{request_id}/case",
    response_model=OpenCaseResponse,
    summary="Open the follow-up case of a request",
)
@inject
async def open_request_case(
    request_id: UUID,
    _: UserModel = Depends(require_admin),  # noqa: B008
    service: PqrsfService = _service,
) -> OpenCaseResponse:
    """Open the case of a request whose case failed at submission; idempotent."""

    return OpenCaseResponse(tracking_code=await service.open_case(request_id))


@admin_router.get(
    "/requests/{request_id}/attachments/{attachment_id}/download",
    summary="Download PQRSF attachment",
    response_class=Response,
)
@inject
async def download_attachment(
    request_id: UUID,
    attachment_id: UUID,
    _: UserModel = Depends(require_admin),  # noqa: B008
    service: PqrsfService = _service,
) -> Response:
    """Return a private attachment only to an administrator."""

    attachment, content = await service.download_attachment(request_id, attachment_id)
    filename = quote(attachment.original_filename)
    return Response(
        content=content,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _page(value: PqrsfPage) -> PqrsfPageResponse:
    return PqrsfPageResponse(
        items=[_request(item) for item in value.items],
        total=value.total,
        page=value.page,
        size=value.size,
    )


__all__ = ["admin_router", "internal_router", "public_router"]
