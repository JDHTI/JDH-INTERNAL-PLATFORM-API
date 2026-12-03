"""Turn the emails of the PQRSF mailbox into cases, keeping each conversation together."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from app.core.errors import DependencyUnavailableError, InvalidInputError
from app.modules.mail.domain import InboundMessage, MailGateway
from app.modules.pqrsf.application.attachment_guard import (
    IMAGE_EXTENSIONS,
    AttachmentGuard,
    extension_of,
    safe_filename,
)
from app.modules.pqrsf.application.feedback import FeedbackService
from app.modules.pqrsf.domain.email import (
    CREATED,
    FAILED,
    IGNORED,
    RECEIVED,
    THREADED,
    CaseAttachment,
    EmailCaseInput,
    EmailMessage,
    ParsedRequest,
    acknowledgment,
    case_attachment_key,
    clean_subject,
    find_case_code,
    fold,
    is_automatic,
    is_forward_reply,
    match_name,
    parse_request,
    strip_quoted_reply,
)
from app.modules.pqrsf.domain.entities import HANDLING_ACKNOWLEDGE, Cause, RequestType, Subject
from app.modules.pqrsf.domain.feedback import ORIGIN_EMAIL, FeedbackFile, feedback_file_key
from app.modules.pqrsf.domain.ports import (
    BinaryStorage,
    EmailCases,
    EmailRepository,
    ImageProcessor,
    MalwareScanner,
    PqrsfRepository,
)
from app.modules.sites.application.service import SiteService
from app.modules.sites.domain.entities import Site

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_TYPE = "peticion"
# Why an email was left alone when the inbox only follows cases that already exist.
FOLLOW_UP_ONLY = "El correo no continúa un caso abierto y el buzón solo da seguimiento"
# Why an answer to a supplier's reply sent on to the customer was left alone.
FORWARD_REPLY = "Responde a una novedad enviada al cliente: esas respuestas no se siguen"
_EXCERPT = 500


@dataclass
class SyncReport:
    """What one pass over the mailbox did."""

    created: int = 0
    threaded: int = 0
    ignored: int = 0
    failed: int = 0


@dataclass(frozen=True)
class _Stored:
    """Attachments saved for a message and those that were turned away."""

    saved: list[CaseAttachment | FeedbackFile]
    rejected: list[dict]


def _trim(value: str | None, size: int) -> str | None:
    cleaned = " ".join((value or "").split())
    return cleaned[:size] or None


class EmailIntakeService:
    """Read the PQRSF inbox and open or extend a case for every message.

    Each message is claimed (a row keyed by its Internet message id) before any
    work, so a repeated delivery never opens a second case, and the steps after the
    case exists (files, acknowledgment) are flagged so a retry resumes where it stopped.
    """

    def __init__(
        self,
        mail: MailGateway,
        emails: EmailRepository,
        cases: EmailCases,
        requests: PqrsfRepository,
        sites: SiteService,
        storage: BinaryStorage,
        image_processor: ImageProcessor,
        malware_scanner: MalwareScanner,
        mailbox: str,
        ignored_senders: Collection[str] = (),
        since: datetime | None = None,
        max_attempts: int = 5,
        max_attachments: int = 10,
        max_attachment_bytes: int = 10 * 1024 * 1024,
        max_total_attachment_bytes: int = 25 * 1024 * 1024,
        allowed_extensions: Collection[str] = (),
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        feedback: FeedbackService | None = None,
        open_cases: bool = True,
    ) -> None:
        """Create the service.

        Args:
            mail (MailGateway): Mailbox access.
            emails (EmailRepository): Stored messages, attachments and cursor.
            cases (EmailCases): Opens cases and writes their timeline.
            requests (PqrsfRepository): Request type catalog.
            sites (SiteService): Site catalog.
            storage (BinaryStorage): Private bucket for attachments.
            image_processor (ImageProcessor): Image sanitation.
            malware_scanner (MalwareScanner): Antivirus.
            mailbox (str): The PQRSF mailbox to read and answer from.
            ignored_senders (Collection[str]): Addresses whose mail never opens a case.
            since (datetime | None): On the very first sync, only mail received from here.
            max_attempts (int): Tries per message before it stays ``failed``.
            max_attachments (int): Files kept per message.
            max_attachment_bytes (int): Largest single file.
            max_total_attachment_bytes (int): Largest sum of files per message.
            allowed_extensions (Collection[str]): Lower-case extensions accepted.
            clock (Callable[[], datetime]): Current instant (replaced in tests).
            feedback (FeedbackService | None): Stores and thanks suggestions and compliments;
                without it they open cases like any other message.
            open_cases (bool): ``False`` makes the inbox follow-up only: an answer joins the
                open case it belongs to (conversation or code in the subject); any other
                email is ignored, so no case opens and no acknowledgment goes out.
        """

        self.open_cases = open_cases
        self.feedback = feedback
        self.mail = mail
        self.emails = emails
        self.cases = cases
        self.requests = requests
        self.sites = sites
        self.storage = storage
        self.guard = AttachmentGuard(
            image_processor,
            malware_scanner,
            allowed_extensions,
            max_attachments,
            max_attachment_bytes,
            max_total_attachment_bytes,
        )
        self.mailbox = mailbox.lower()
        self.own_addresses = {self.mailbox, *(a.lower() for a in ignored_senders)}
        self.since = since
        self.max_attempts = max_attempts
        self.clock = clock

    # --- Sync ---

    async def sync(self) -> SyncReport:
        """Process what arrived since the last pass, then retry what failed.

        The cursor advances only after every listed message was claimed, so a
        message is never skipped; one that fails midway is retried from its row.
        """

        report = SyncReport()
        delta_link = await self.emails.get_delta_link(self.mailbox)
        cutoff = (self.since or self.clock()) if delta_link is None else None
        result = await self.mail.list_new_messages(self.mailbox, delta_link)
        tried: set[UUID] = set()
        for graph_id in result.message_ids:
            message = await self.mail.get_message(self.mailbox, graph_id)
            if message is None or (cutoff is not None and message.received_at < cutoff):
                continue
            handled = await self._handle(message, None, report)
            if handled is not None:
                tried.add(handled.id)
        await self.emails.save_delta_link(self.mailbox, result.delta_link)

        # A message that just failed waits for the next pass: whatever broke
        # (antivirus, bucket) is unlikely to be back within seconds.
        for stored in await self.emails.list_retryable(self.max_attempts):
            if stored.id in tried:
                continue
            message = await self.mail.get_message(self.mailbox, stored.graph_id)
            if message is None:
                stored.status, stored.error = IGNORED, "El correo ya no existe en el buzón"
                await self.emails.save_message(stored)
                continue
            await self._handle(message, stored, report)
        if report.created or report.threaded or report.failed:
            logger.info(
                "PQRSF mail sync: %s opened, %s threaded, %s ignored, %s failed",
                report.created,
                report.threaded,
                report.ignored,
                report.failed,
            )
        return report

    async def _handle(
        self, message: InboundMessage, row: EmailMessage | None, report: SyncReport
    ) -> EmailMessage | None:
        """Process one message; ``None`` means it was already stored (a repeated delivery)."""

        if row is None:
            row = EmailMessage(
                id=uuid4(),
                internet_message_id=message.internet_message_id,
                graph_id=message.graph_id,
                conversation_id=message.conversation_id,
                mailbox=self.mailbox,
                sender_address=message.sender_address,
                sender_name=message.sender_name,
                subject=message.subject,
                body_text=message.body_text,
                received_at=message.received_at,
                status=RECEIVED,
            )
            if not await self.emails.add_message(row):
                return None
        row.attempts += 1
        try:
            await self._route(message, row)
        except Exception as exc:
            logger.exception("Could not process email %s", message.internet_message_id)
            row.status, row.error = FAILED, str(exc)[:500]
            report.failed += 1
        else:
            row.error = None
            if row.status == IGNORED:
                report.ignored += 1
            elif row.status == THREADED:
                report.threaded += 1
            else:
                report.created += 1
        await self.emails.save_message(row)
        return row

    # --- Routing ---

    async def _route(self, message: InboundMessage, row: EmailMessage) -> None:
        feedback_id = row.detail.get("feedback_id")
        if row.case_id is None and not feedback_id:
            if is_forward_reply(message.subject):
                # «Novedad caso …» told the customer its answers are not followed.
                row.status, row.detail = IGNORED, {**row.detail, "reason": FORWARD_REPLY}
                return
            reason = is_automatic(message.headers, message.sender_address, self.own_addresses)
            if reason:
                row.status, row.detail = IGNORED, {**row.detail, "reason": reason}
                return
            existing = await self._open_case_of(message)
            if not self.open_cases and (existing is None or existing.is_closed):
                # Follow-up only: an email that continues no open case is left alone, and
                # nobody is answered.
                row.status = IGNORED
                row.detail = {**row.detail, "reason": FOLLOW_UP_ONLY}
                return
            if existing is not None:
                await self._join(message, row, existing)
            else:
                await self._open(message, row, None)
            feedback_id = row.detail.get("feedback_id")
        # Past this point the case (or the stored message) exists: each step is flagged so
        # a retry resumes.
        if not row.detail.get("files_done"):
            stored = await self._store_attachments(message, row)
            row.detail = {
                **row.detail,
                "files_done": True,
                "files": [a.original_filename for a in stored.saved],
                "rejected_files": stored.rejected,
            }
            await self.emails.save_message(row)
        code = row.detail.get("code") or row.detail.get("category")
        if feedback_id and self.feedback is not None and not row.detail.get("ack_sent"):
            await self.feedback.acknowledge_by_id(
                UUID(feedback_id), message.graph_id, message.conversation_id
            )
            row.detail = {**row.detail, "ack_sent": True}
            await self.emails.save_message(row)
        if row.detail.get("opened") and not row.detail.get("ack_sent"):
            await self.mail.reply(
                self.mailbox,
                message.graph_id,
                acknowledgment(code, bool(row.detail.get("needs_review"))),
            )
            row.detail = {**row.detail, "ack_sent": True}
            await self.emails.save_message(row)
        try:
            await self.mail.mark_processed(self.mailbox, message.graph_id, code)
        except DependencyUnavailableError:
            logger.warning("Could not mark email %s as processed", message.internet_message_id)
        # A retried message comes back as ``failed``: settle it by what it did.
        row.status = CREATED if row.detail.get("opened") or feedback_id else THREADED

    async def _open_case_of(self, message: InboundMessage):
        """The open case this message continues, found by conversation then by subject code."""

        case_id = (
            await self.emails.find_case_by_conversation(message.conversation_id)
            if message.conversation_id
            else None
        )
        if case_id is None:
            code = find_case_code(message.subject)
            case_id = await self.emails.find_case_by_code(code) if code else None
        if case_id is None:
            return None
        return await self.cases.find_case(case_id)

    async def _join(self, message: InboundMessage, row: EmailMessage, case) -> None:
        if case.is_closed:
            # A closed case is not reopened (it would distort its response times):
            # the message starts a new case that points back to it.
            await self._open(message, row, case.code)
            return
        text = strip_quoted_reply(message.body_text)
        await self.cases.record_email(
            case.id,
            row.id,
            message.sender_address,
            text[:_EXCERPT],
            {"subject": message.subject},
        )
        row.case_id, row.status = case.id, THREADED
        row.detail = {**row.detail, "code": case.code}
        # The sales executive answering a pickup order request: «OR: número» goes to the case.
        try:
            number = await self.cases.register_pickup_order_reply(
                case.id, row.id, message.sender_address, text
            )
        except Exception:
            logger.exception("Could not read a pickup order from email %s", row.id)
            number = None
        if number:
            row.detail = {**row.detail, "pickup_order": number}
        await self.emails.save_message(row)

    async def _open(self, message: InboundMessage, row: EmailMessage, related: str | None) -> None:
        parsed = parse_request(message.body_text)
        request_type = await self._request_type(parsed)
        site = await self._site(parsed)
        review = (
            parsed.free_text
            or not parsed.description
            or (parsed.request_type is not None and request_type is None)
            or (parsed.site is not None and site is None)
        )
        chosen = request_type or await self._type_of_thread(message)
        chosen = chosen or await self._default_type()
        description = parsed.description or message.body_text.strip() or "(sin contenido)"
        if chosen.handling == HANDLING_ACKNOWLEDGE and self.feedback is not None:
            await self._store_feedback(message, row, parsed, chosen, site, description)
            return
        subject_ref, cause_ref, unmatched = await self._classification(parsed, chosen)
        review = review or unmatched
        # The case subject is what the client wrote in the Subject of the email, the same
        # text the team sees in the mailbox. A different «Motivo:» line is not lost: it
        # opens the description.
        header = _trim(clean_subject(message.subject), 200)
        reason = _trim(parsed.subject, 200)
        if reason and header and fold(reason) != fold(header):
            description = f"Motivo: {reason}\n\n{description}"
        case = await self.cases.open_from_email(
            EmailCaseInput(
                request_type=chosen,
                site=site,
                received_at=message.received_at,
                subject=header or reason,
                description=description,
                requester_name=_trim(parsed.requester_name or message.sender_name, 200),
                requester_email=message.sender_address,
                business_name=_trim(parsed.business_name, 200),
                nit=_trim(parsed.nit, 30),
                message_id=row.id,
                related_code=related,
                subject_ref=subject_ref,
                cause_ref=cause_ref,
            )
        )
        row.case_id, row.status = case.id, CREATED
        row.detail = {**row.detail, "code": case.code, "needs_review": review, "opened": True}
        if related:
            row.detail["related_case"] = related
        await self.emails.save_message(row)

    async def _type_of_thread(self, message: InboundMessage) -> RequestType | None:
        """The type of the suggestion or compliment this conversation began.

        A person who answers the thank-you ("gracias") without the template is still
        talking about their suggestion: it must not open a petition.
        """

        if self.feedback is None or not message.conversation_id:
            return None
        found = await self.emails.find_feedback_by_conversation(message.conversation_id)
        return await self.feedback.kind_of(found) if found else None

    async def _store_feedback(
        self,
        message: InboundMessage,
        row: EmailMessage,
        parsed: ParsedRequest,
        kind: RequestType,
        site: Site | None,
        description: str,
    ) -> None:
        """A suggestion or compliment: kept apart from the cases and thanked, no case opened."""

        assert self.feedback is not None
        feedback = await self.feedback.record(
            request_type=kind,
            origin=ORIGIN_EMAIL,
            full_name=parsed.requester_name or message.sender_name or message.sender_address,
            email=message.sender_address,
            body=description,
            subject=_trim(clean_subject(message.subject), 200) or _trim(parsed.subject, 200),
            business_name=_trim(parsed.business_name, 200),
            site=site,
            email_message_id=row.id,
        )
        row.status = CREATED
        row.detail = {**row.detail, "feedback_id": str(feedback.id), "category": kind.name}
        await self.emails.save_message(row)

    async def _classification(
        self, parsed: ParsedRequest, request_type: RequestType
    ) -> tuple[Subject | None, Cause | None, bool]:
        """The subject and cause of the catalog named by ``Novedad:`` and ``Causal:``.

        A cause alone is enough when its name belongs to a single subject. Returns also
        whether something was typed that did not match (the case then needs review).
        """

        if parsed.novelty is None and parsed.cause is None:
            return None, None, False
        subjects = [
            item
            for item in await self.requests.list_subjects()
            if item.offered_to(request_type.code)
        ]
        subject = match_name(
            parsed.novelty, [(s.name, s) for s in subjects] + [(s.code, s) for s in subjects]
        )
        cause = None
        if parsed.cause:
            pool = subject.causes if subject else tuple(c for s in subjects for c in s.causes)
            matches = [c for c in pool if fold(parsed.cause) in (fold(c.name), fold(c.code))]
            # «Otro» exists in every subject: without the subject it says nothing.
            cause = matches[0] if len(matches) == 1 else None
        if cause is not None and subject is None:
            subject = next(s for s in subjects if s.id == cause.subject_id)
        unmatched = (parsed.novelty is not None and subject is None) or (
            parsed.cause is not None and cause is None
        )
        return subject, cause, unmatched

    async def _request_type(self, parsed: ParsedRequest) -> RequestType | None:
        options = []
        for item in await self.requests.list_request_types():
            options += [(item.name, item), (item.code, item)]
        return match_name(parsed.request_type, options)

    async def _default_type(self) -> RequestType:
        types = await self.requests.list_request_types()
        chosen = next((t for t in types if t.code == DEFAULT_REQUEST_TYPE), None) or next(
            iter(types), None
        )
        if chosen is None:
            raise DependencyUnavailableError("No hay tipos de solicitud configurados")
        return chosen

    async def _site(self, parsed: ParsedRequest) -> Site | None:
        options: list[tuple[str | None, Site]] = []
        for site in await self.sites.list_sites():
            options += [(site.name, site), (site.code, site), (site.abbreviation, site)]
        return match_name(parsed.site, options)

    # --- Attachments ---

    async def _store_attachments(self, message: InboundMessage, row: EmailMessage) -> _Stored:
        """Validate, clean, scan and store the files of a message under its case.

        A file that fails validation is reported, never fatal. A scanner or bucket
        outage raises instead, so the whole step is retried; nothing is recorded
        until every object is stored, and stored objects are removed on failure.
        """

        feedback_id = UUID(row.detail["feedback_id"]) if row.detail.get("feedback_id") else None
        if not message.has_attachments or (row.case_id is None and feedback_id is None):
            return _Stored([], [])
        files = await self.mail.list_attachments(self.mailbox, message.graph_id)
        saved: list[CaseAttachment | FeedbackFile] = []
        rejected: list[dict] = []
        keys: list[str] = []
        total = 0
        # What the case already holds: a signature logo repeated in every reply, or a
        # file sent twice, is kept once.
        if feedback_id is not None:
            assert self.feedback is not None
            held = await self.feedback.files_of(feedback_id)
        else:
            held = await self.emails.list_attachments(row.case_id)
        known = {a.checksum_sha256 for a in held}
        try:
            for file in files:
                if (
                    file.is_inline
                    and extension_of(safe_filename(file.name)) not in IMAGE_EXTENSIONS
                ):
                    continue  # embedded objects that are not pictures
                reason = self.guard.refuse(file.name, file.size, len(saved), total)
                if reason:
                    rejected.append({"name": file.name, "reason": reason})
                    continue
                content = await self.mail.download_attachment(
                    self.mailbox, message.graph_id, file.id
                )
                try:
                    clean = await self.guard.clean(file.name, content)
                except InvalidInputError as exc:
                    rejected.append({"name": file.name, "reason": str(exc)})
                    continue
                name, extension, content_type, data = clean
                checksum = hashlib.sha256(data).hexdigest()
                if checksum in known:
                    continue
                known.add(checksum)
                attachment_id = uuid4()
                if feedback_id is not None:
                    key = feedback_file_key(feedback_id, attachment_id, extension)
                else:
                    key = case_attachment_key(row.case_id, attachment_id, extension)
                await self.storage.put_object(key, data, content_type)
                keys.append(key)
                total += len(data)
                details = {
                    "id": attachment_id,
                    "original_filename": name,
                    "extension": extension,
                    "content_type": content_type,
                    "size_bytes": len(data),
                    "checksum_sha256": checksum,
                    "storage_key": key,
                    "created_at": self.clock(),
                }
                if feedback_id is not None:
                    saved.append(FeedbackFile(feedback_id=feedback_id, **details))
                else:
                    saved.append(CaseAttachment(case_id=row.case_id, message_id=row.id, **details))
            if feedback_id is not None:
                assert self.feedback is not None
                await self.feedback.add_files([f for f in saved if isinstance(f, FeedbackFile)])
            else:
                await self.emails.add_attachments(
                    [a for a in saved if isinstance(a, CaseAttachment)]
                )
        except Exception:
            for key in keys:
                try:
                    await self.storage.delete_object(key)
                except Exception:
                    logger.warning("Could not remove orphan object %s", key)
            raise
        if rejected and row.case_id is not None:
            await self.cases.record_email(
                row.case_id,
                row.id,
                message.sender_address,
                "Adjuntos no almacenados",
                {"rejected_files": rejected},
            )
        return _Stored(saved, rejected)
