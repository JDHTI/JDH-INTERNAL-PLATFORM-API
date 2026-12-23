"""Typed application configuration loaded from environment variables."""

import re
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIGURED_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Environment(StrEnum):
    """Supported runtime environments."""

    DEV = "dev"
    TEST = "test"
    PROD = "prod"


class Settings(BaseSettings):
    """Application settings loaded from a local .env file or the environment."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    APP_NAME: str = "Internal Platform API"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: Environment = Environment.DEV
    DEBUG: bool = False
    PORT: int = 8000
    API_PREFIX: str = "/api"
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: str = "*"

    # Microsoft Entra ID / browser SSO. Tokens are kept in HttpOnly cookies by
    # the API; the browser client never receives them in a response body.
    ENTRA_TENANT_ID: str = ""
    ENTRA_CLIENT_ID: str = ""
    ENTRA_CLIENT_SECRET: SecretStr = SecretStr("")
    ENTRA_API_AUDIENCE: str = ""
    ENTRA_API_SCOPE: str = "access_as_user"
    ENTRA_REDIRECT_URI: str = "http://localhost:8000/api/v1/auth/callback"
    AUTH_FRONTEND_REDIRECT_URI: str = ""
    AUTH_DEV_BYPASS: bool = False
    AUTH_DEV_USER_OBJECT_ID: str = "development-user"
    AUTH_DEV_USER_EMAIL: str = "developer@localhost"
    AUTH_DEV_USER_NAME: str = "Development Administrator"
    AUTH_DEV_SEED_ANALYST_EMAIL: str = "analista.ti@jdh.com.co"
    AUTH_DEV_SEED_TENANT_ID: str = ""
    AUTH_DEV_SEED_MOCK_PREFIX: str = "development-mock"
    # The single platform owner (global role ``owner``), set by migration 0041 and
    # scripts/set-owner.py. Never assignable through the API.
    PLATFORM_OWNER_EMAIL: str = "analista.ti@jdh.com.co"
    AUTH_COOKIE_DOMAIN: str | None = None
    AUTH_COOKIE_SAMESITE: str = "lax"
    AUTH_COOKIE_SECURE: bool | None = None
    AUTH_ACCESS_COOKIE_NAME: str = "internal_platform_access"
    AUTH_REFRESH_COOKIE_NAME: str = "internal_platform_refresh"
    AUTH_STATE_COOKIE_NAME: str = "internal_platform_oidc_state"
    AUTH_ACCESS_COOKIE_MAX_AGE: int = 3600
    AUTH_REFRESH_COOKIE_MAX_AGE: int = 2_592_000
    AUTH_STATE_COOKIE_MAX_AGE: int = 600

    DATABASE_URL: SecretStr = SecretStr(
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/internal_platform"
    )
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_TIMEOUT: int = 10
    DATABASE_CONNECT_TIMEOUT_SECONDS: float = 2.0

    # Read-only external data provider. The first adapter uses PostgreSQL and
    # reads only the configured consumption schema.
    DWH_ENABLED: bool = True
    DWH_PROVIDER: str = "postgres"
    DWH_HOST: str = ""
    DWH_PORT: int = 5432
    DWH_DATABASE: str = ""
    DWH_USER: str = ""
    DWH_PASSWORD: SecretStr = SecretStr("")
    DWH_SCHEMA: str = "consumo"
    DWH_CLIENTS_VIEW: str = "clientes"
    DWH_POOL_MIN_SIZE: int = 1
    DWH_POOL_MAX_SIZE: int = 5
    DWH_CONNECT_TIMEOUT_SECONDS: float = 2.0
    DWH_COMMAND_TIMEOUT_SECONDS: float = 10.0
    DWH_CURSOR_SECRET: SecretStr = SecretStr("")

    REDIS_URL: SecretStr = SecretStr("redis://:redis@127.0.0.1:6379/0")
    REDIS_KEY_PREFIX: str = "internal-platform"
    REDIS_DEFAULT_TTL_SECONDS: int = 3600
    # Connect and read timeout of every Redis call. 5 s since 2026-12-04: during a deploy the
    # server's disk is busy and Redis took more than 2 s to answer.
    REDIS_CONNECT_TIMEOUT_SECONDS: float = 5.0

    # Public and administrative API protection. Values are intentionally
    # separate so each module can choose a tolerance profile without code edits.
    # Three levels per client address, applied to every endpoint by app/core/rate_policy.py:
    # read (queries), relaxed (changes) and strict (costly or open to the public).
    RATE_LIMIT_READ_REQUESTS: int = 600
    RATE_LIMIT_READ_WINDOW_SECONDS: int = 60
    RATE_LIMIT_RELAXED_REQUESTS: int = 120
    RATE_LIMIT_RELAXED_WINDOW_SECONDS: int = 60
    RATE_LIMIT_STRICT_REQUESTS: int = 5
    RATE_LIMIT_STRICT_WINDOW_SECONDS: int = 600
    RATE_LIMIT_TRUSTED_PROXY_IPS: str = ""
    # Public forms (POST /public/*): one budget for every visitor together, so a flood from
    # many addresses cannot get past the per-address limit; and a cap on the request body,
    # checked before it is read.
    RATE_LIMIT_PUBLIC_GLOBAL_REQUESTS: int = 100
    RATE_LIMIT_PUBLIC_GLOBAL_WINDOW_SECONDS: int = 3600
    # Room for the PQRSF evidence: 25 MB of images plus a 20 MB video and the form fields.
    PUBLIC_MAX_BODY_MB: int = 50
    # Cloudflare Turnstile secret; empty leaves the CAPTCHA off. When set, public POSTs must
    # carry a valid token in the X-Captcha-Token header.
    PUBLIC_CAPTCHA_SECRET: SecretStr = SecretStr("")
    PUBLIC_CAPTCHA_VERIFY_URL: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

    S3_ENDPOINT_URL: str = "http://127.0.0.1:9000"
    S3_REGION: str = "us-east-1"
    S3_ACCESS_KEY_ID: str = "minioadmin"
    S3_SECRET_ACCESS_KEY: SecretStr = SecretStr("minioadmin")
    S3_BUCKET: str = "internal-platform"
    S3_CONNECT_TIMEOUT_SECONDS: float = 2.0
    # Host used to sign download URLs. The signature covers the host, so it
    # must be the one the browser reaches; empty means S3_ENDPOINT_URL.
    S3_PUBLIC_ENDPOINT_URL: str = ""

    # Gotenberg (LibreOffice in its own container) turns the Word documents the platform
    # fills, such as the improvement opportunity (OM), into PDF. Empty keeps them as Word.
    GOTENBERG_URL: str = ""
    GOTENBERG_TIMEOUT_SECONDS: float = 60.0

    # Employee directory: a nightly copy of the Entra users (Microsoft Graph, application
    # permission User.Read.All). The app registration may differ from the SSO one; an
    # empty tenant falls back to ENTRA_TENANT_ID.
    DIRECTORY_GRAPH_TENANT_ID: str = ""
    DIRECTORY_GRAPH_CLIENT_ID: str = ""
    DIRECTORY_GRAPH_CLIENT_SECRET: SecretStr = SecretStr("")
    # The background sync runs every day at this local time (HH:MM in the timezone).
    DIRECTORY_SYNC_ENABLED: bool = False
    DIRECTORY_SYNC_AT: str = "23:59"
    DIRECTORY_SYNC_TIMEZONE: str = "America/Bogota"
    # At start-up, sync once when no sync succeeded in the last 24 hours.
    DIRECTORY_SYNC_CATCH_UP: bool = True
    # Users whose manager and photo are read from Graph at the same time.
    DIRECTORY_SYNC_BATCH_SIZE: int = 10
    # Mail domains (comma-separated) of the employees the directory shows by default.
    DIRECTORY_CORPORATE_DOMAINS: str = "jdh.com.co"

    # Document management
    DOCUMENTS_MAX_UPLOAD_MB: int = 25
    DOCUMENTS_ALLOWED_EXTENSIONS: str = (
        "pdf,doc,docx,xls,xlsx,xlsm,csv,ppt,pptx,txt,png,jpg,jpeg,zip"
    )
    DOCUMENTS_DOWNLOAD_URL_TTL_SECONDS: int = 300

    # Public PQRSF uploads are stricter than the internal document manager.
    PQRSF_MAX_ATTACHMENTS: int = 5
    PQRSF_MAX_ATTACHMENT_MB: int = 5
    PQRSF_MAX_TOTAL_ATTACHMENT_MB: int = 25
    PQRSF_MAX_IMAGE_PIXELS: int = 20_000_000
    # Evidence videos are not re-encoded: few and short.
    PQRSF_MAX_VIDEOS: int = 1
    PQRSF_MAX_VIDEO_MB: int = 20
    PQRSF_CLAMAV_HOST: str = "clamav"
    PQRSF_CLAMAV_PORT: int = 3310
    PQRSF_CLAMAV_TIMEOUT_SECONDS: float = 10.0
    # Members of this area (plus platform admins) manage PQRSF follow-up.
    PQRSF_MANAGER_AREA_SLUG: str = "calidad"
    PQRSF_TIMEZONE: str = "America/Bogota"
    PQRSF_HOLIDAYS_COUNTRY: str = "CO"
    # Public holidays API for the business-day check of the timers (Nager.Date, no key).
    PQRSF_HOLIDAYS_API_URL: str = "https://date.nager.at/api/v3"
    # Emails sent from the PQRSF mailbox: assignment notices and the two timers.
    PQRSF_NOTIFICATIONS_ENABLED: bool = False
    # Frontend root used for links in the emails (blank leaves the links out).
    PQRSF_UI_BASE_URL: str = ""
    # Testing: send every PQRSF email to this address instead of its recipient.
    PQRSF_NOTIFY_REDIRECT: str = ""
    # Data-treatment policy the forms link to; the requester must accept it to send.
    PQRSF_DATA_POLICY_URL: str = "https://tienda.jdh.com.co/privacidad"
    # Automatic thank-yous one address can get per 24 hours (suggestions and compliments).
    PQRSF_FEEDBACK_REPLIES_PER_EMAIL_PER_DAY: int = 3
    # Certificates answered automatically come from files of this area of the document manager.
    PQRSF_CERTIFICATES_AREA_SLUG: str = "calidad"
    # Emails with certificates one address receives per 24 hours, and attachments per email.
    PQRSF_DOCUMENT_EMAILS_PER_ADDRESS_PER_DAY: int = 5
    PQRSF_DOCUMENT_EMAIL_MAX_MB: int = 15

    # Members of this area (plus platform admins) manage supplier supports.
    SUPPLIER_SUPPORTS_MANAGER_AREA_SLUG: str = "bi"
    # Largest file, and most rows, of a bulk load of supports: 20,000 rows since 2026-12-04 (a
    # collaborator's request; it was 10,000), and 20 MB so a file that size still fits.
    SUPPLIER_SUPPORTS_MAX_UPLOAD_MB: int = 20
    SUPPLIER_SUPPORTS_MAX_BULK_ROWS: int = 20000
    # Area (document manager) and folder that keep the supporting files of supports: the
    # supports master belongs to BI, so its proofs are listed in BI's document manager. The
    # supports managers file them there even when they are not members of that area.
    SUPPLIER_SUPPORTS_DOCUMENTS_AREA_SLUG: str = "bi"
    SUPPLIER_SUPPORTS_DOCUMENTS_FOLDER: str = "soporte_apoyos"
    # Margin requests assigned to a coordinator or director (2026-12-16): the directors (by
    # e-mail, comma-separated) whose requests the platform administrators decide instead.
    INTERNAL_REQUESTS_ADMINS_DECIDE_EMAILS: str = "roberto.montoya@jdh.com.co"
    # Area whose requests page the assigned coordinator or director opens from the bell.
    INTERNAL_REQUESTS_APPROVER_AREA_SLUG: str = "comercial"
    # People (comma-separated e-mails) who decide every margin request as BI does
    # (2026-12-16); only directors are assigned requests.
    INTERNAL_REQUESTS_REVIEWER_EMAILS: str = "johan.mazo@jdh.com.co"
    # Most supports one upload may be linked to.
    SUPPLIER_SUPPORTS_MAX_ATTACH_SUPPORTS: int = 1000
    # SIG formats (2026-12-10): the area whose document manager keeps the original sheets, the
    # supports and the historical workbooks (one folder per format). The keys ``formatos`` and
    # ``gestion-formatos`` count in any area where they are on, so an operator of another area
    # (the forklift check) registers once an administrator turns ``formatos`` on there.
    SIG_FORMATS_AREA_SLUG: str = "sst"
    # Rows per DWH page and per upsert when syncing the commercial masters.
    MASTERS_SYNC_BATCH_SIZE: int = 2000
    # The master catalog reads the DWH live (/masters): seconds for a count or a page, and
    # master queries running at once on the DWH.
    MASTERS_DWH_QUERY_TIMEOUT_SECONDS: float = 15.0
    MASTERS_DWH_MAX_CONCURRENT: int = 3
    # Largest margin file a manager can upload to update the product margins.
    PRODUCT_MARGINS_MAX_UPLOAD_MB: int = 20

    # Costos (Abastecimiento). The novelty threshold is no setting since 2026-12-09: it lives in
    # Abastecimiento's «Ajuste de criterios» (±1 % by default); a COSTS_NOVELTY_THRESHOLD left in
    # an .env is ignored.
    # Longest period the entries analysis reads at once, and how long a period is kept.
    COSTS_ENTRIES_MAX_RANGE_DAYS: int = 200
    COSTS_ENTRIES_CACHE_SECONDS: int = 600
    # Seconds for the warehouse's entries query (half a year reads in about 10 s).
    COSTS_DWH_TIMEOUT_SECONDS: float = 60.0
    # The novelties job re-reads these days (the warehouse re-reads 45) and never copies
    # entries older than the start date.
    COSTS_NOVELTIES_SYNC_DAYS: int = 45
    COSTS_NOVELTIES_START_DATE: date = date(2026, 11, 1)
    # The supplier's credit note: one PDF or picture.
    COSTS_CREDIT_NOTE_MAX_MB: int = 10
    COSTS_CREDIT_NOTE_EXTENSIONS: str = "pdf,png,jpg,jpeg"
    # Largest «MAESTRA» workbook a supplier may return.
    COSTS_INCREASES_MAX_UPLOAD_MB: int = 10
    # The supplier's support of an increase (its letter or email as PDF, a picture, a sheet),
    # kept in the bucket under the area: ``areas/<COSTS_AREA_SLUG>/costos/…``.
    COSTS_AREA_SLUG: str = "abastecimiento"
    COSTS_INCREASE_SUPPORT_MAX_MB: int = 10
    COSTS_INCREASE_SUPPORT_EXTENSIONS: str = "pdf,png,jpg,jpeg,webp,xlsx,xls,docx,doc"

    # Nivel de servicio (Abastecimiento). The daily job copies the lines of the fulfilled orders
    # from the warehouse view, re-reading these days (the warehouse re-reads 45); the first run
    # copies from the start date. The ABCD classes rank the requested value of the closed months
    # with these cuts (A, B, C; the rest D). A service level is green above the first band and
    # amber from the second.
    SERVICE_LEVEL_DWH_VIEW: str = "pedidos_venta_lineas"
    SERVICE_LEVEL_DWH_TIMEOUT_SECONDS: float = 300.0
    SERVICE_LEVEL_SYNC_DAYS: int = 45
    # The history goes back to the start (the warehouse view begins in 2024), a few whole months
    # per run; only these order documents count («OR» stays out, 2026-11-30).
    SERVICE_LEVEL_START_DATE: date = date(2024, 1, 1)
    SERVICE_LEVEL_BACKFILL_MONTHS: int = 6
    SERVICE_LEVEL_DOCUMENT_TYPES: str = "PV,PVR"
    # The area's workbook of pending lines (a month is about 22 MB).
    SERVICE_LEVEL_MAX_UPLOAD_MB: int = 60
    SERVICE_LEVEL_MAX_RANGE_DAYS: int = 370
    SERVICE_LEVEL_ABCD_CUTS: str = "0.80,0.95,0.99"
    SERVICE_LEVEL_ABCD_MONTHS: int = 2
    SERVICE_LEVEL_BANDS: str = "0.96,0.90"

    # Nivel de servicio de proveedores (Abastecimiento). The daily job copies the lines of the
    # purchase orders fulfilled in the last days (and whole months back to the start, a few per
    # run) with their entries, and re-reads the order headers of these days to find original
    # orders; on Sundays it copies every header. Only these order documents count.
    SUPPLIER_SERVICE_LEVEL_DWH_VIEW: str = "ordenes_compra_lineas"
    SUPPLIER_SERVICE_LEVEL_ENTRIES_VIEW: str = "entradas_compras"
    SUPPLIER_SERVICE_LEVEL_DWH_TIMEOUT_SECONDS: float = 300.0
    SUPPLIER_SERVICE_LEVEL_SYNC_DAYS: int = 45
    SUPPLIER_SERVICE_LEVEL_ORDERS_DAYS: int = 200
    SUPPLIER_SERVICE_LEVEL_START_DATE: date = date(2024, 1, 1)
    SUPPLIER_SERVICE_LEVEL_BACKFILL_MONTHS: int = 6
    SUPPLIER_SERVICE_LEVEL_DOCUMENT_TYPES: str = "ODC"
    SUPPLIER_SERVICE_LEVEL_MAX_RANGE_DAYS: int = 370
    # The suppliers' delivery days are working days, Monday to Saturday (false: calendar days).
    SUPPLIER_SERVICE_LEVEL_BUSINESS_DAYS: bool = True
    # The dashboard ranks suppliers and references by the value ordered in the period: A up to
    # the first running share, B the second, C the third, the rest D.
    SUPPLIER_SERVICE_LEVEL_ABCD_CUTS: str = "0.80,0.95,0.99"

    # Inventarios (Ventas e inventarios). Read live from the DWH: today's stock against the cost
    # of the sales of a window of days. Answers are kept a few minutes (the stock photo changes
    # four times a day) and the query stops before the proxy's 30 s.
    INVENTORY_DWH_TIMEOUT_SECONDS: float = 25.0
    INVENTORY_CACHE_SECONDS: float = 600.0
    # The sales window is fixed (2026-12-23): the screen no longer picks it.
    INVENTORY_DEFAULT_WINDOW_DAYS: int = 30
    INVENTORY_MAX_WINDOW_DAYS: int = 365
    # Days of inventory from which a reference counts as overstock, unless the screen asks.
    INVENTORY_DEFAULT_OVERSTOCK_DAYS: int = 60
    # Compras ingresadas keeps its answers longer: the entries change once a day, with the
    # morning load of the DWH.
    PURCHASES_ENTRIES_CACHE_SECONDS: float = 3600.0

    # Ventas y márgenes. The daily job copies the sales by day from the start (a year back, for
    # comparisons), the month in course, the one before and a few missing months per run.
    SALES_START_DATE: date = date(2025, 1, 1)
    SALES_MONTHS_PER_RUN: int = 6
    SALES_DWH_TIMEOUT_SECONDS: float = 300.0
    SALES_MAX_RANGE_DAYS: int = 1100

    # Liquidación de apoyos. A month of sales reads in seconds warm but minutes cold, so the
    # warehouse query waits long; months before the start were not loaded in the platform.
    SUPPORT_SETTLEMENTS_DWH_TIMEOUT_SECONDS: float = 600.0
    SUPPORT_SETTLEMENTS_START_PERIOD: str = "2026-10"

    # Presupuesto comercial. The board offers months from the start; sales are copied by month
    # from a year before it (its comparison with last year), a few missing months per run.
    COMMERCIAL_BUDGET_START_PERIOD: str = "2026-01"
    COMMERCIAL_BUDGET_BACKFILL_MONTHS: int = 24
    COMMERCIAL_BUDGET_DWH_TIMEOUT_SECONDS: float = 300.0
    COMMERCIAL_BUDGET_MAX_UPLOAD_MB: int = 10
    # Areas whose leader (or responsible) closes and reopens a month.
    COMMERCIAL_BUDGET_LEADER_AREA_SLUGS: str = "bi,comercial"
    # Maestro de vendedores: dwh-platform (the warehouse's API) takes the upload. A blank URL
    # leaves the upload off; the key is sent as ``X-API-Key``.
    DWH_PLATFORM_URL: str = ""
    DWH_PLATFORM_API_KEY: SecretStr = SecretStr("")
    DWH_PLATFORM_TIMEOUT_SECONDS: float = 120.0
    VENDOR_MASTER_MAX_UPLOAD_MB: int = 10
    # Actualización de maestros: the same dwh-api launches a DWH master's sequence
    # (POST /secuencias/{nombre}/lanzar) and a background loop follows it every
    # MASTERS_REFRESH_POLL_SECONDS, MASTERS_REFRESH_MAX_HOURS at most. Off, nothing is launched.
    MASTERS_REFRESH_ENABLED: bool = False
    MASTERS_REFRESH_POLL_SECONDS: int = 45
    MASTERS_REFRESH_MAX_HOURS: float = 3.0
    MASTERS_REFRESH_TIMEOUT_SECONDS: float = 15.0
    # Area of the panel, for the link of the notice when a refresh ends.
    MASTERS_REFRESH_AREA_SLUG: str = "bi"

    # Area whose roles grant `validador-pedidos: manage` (upload, approve, re-run). Empty means
    # every area the catalog lists for the module (BI and Comercial); a slug narrows it to one.
    ORDER_VALIDATION_MANAGER_AREA_SLUG: str = ""
    ORDER_VALIDATION_MAX_UPLOAD_MB: int = 10
    ORDER_VALIDATION_MAX_LINES: int = 10_000
    # Order-level release rules, in margin points / percent: a line more than
    # MAX_POINTS_BELOW_TARGET points below its target holds the order back, and an order at
    # TOLERANCE_MIN_ORDER_MARGIN % or more is released with up to TOLERANCE_MAX_LINES lines
    # below their target (each within those points).
    ORDER_VALIDATION_MAX_POINTS_BELOW_TARGET: Decimal = Decimal("4")
    ORDER_VALIDATION_TOLERANCE_MIN_ORDER_MARGIN: Decimal = Decimal("18")
    ORDER_VALIDATION_TOLERANCE_MAX_LINES: int = 2

    # Quoter: members of this area (plus platform admins) quote customers' price lists. A new
    # price may leave the margin at most MAX_POINTS_BELOW_TARGET points below the target.
    QUOTATIONS_MANAGER_AREA_SLUG: str = "comercial"
    # Members of this area (plus admins) validate a confirmed price list; then its files are
    # released. BI keeps the price lists and the margin master, and quotes too.
    QUOTATIONS_APPROVER_AREA_SLUG: str = "bi"
    # The call center (2026-11-23): its members quote any customer (the whole master) and see
    # only their own quotations; its leader sees those of every member of the area.
    QUOTATIONS_CALL_CENTER_AREA_SLUG: str = "call-center"
    QUOTATIONS_MAX_POINTS_BELOW_TARGET: Decimal = Decimal("1")
    # Percent within which the inventory cost, the quotation and the latest price increase
    # agree (2026-12-04): until they do, the suggestion never goes under the current price; a
    # lot bought at another cost is still being sold (BI: no step-by-step price cuts).
    QUOTATIONS_COST_CONVERGENCE_PCT: Decimal = Decimal("2")
    # Seller codes that are the company's own accounts, not salespeople (2026-12-04, Daniel):
    # class 22 «VARIOS» (0001, 0010, 0048, 0257 SERVICIOS JDH, 0314 JDH MARKET, 1112) and the
    # generic ones (1111 ACO URABA, 0077 and 200 CALL CENTER, 9999 and 2222 CLIENTE OCASIONAL,
    # 0197 HOGARES JDH). Only administrators see their branches; a commercial branch always
    # decides over them. Temporary until the DWH marks them (consumo.vendedores).
    SALES_INTERNAL_ACCOUNTS: str = "0001,0010,0048,0257,0314,1112,1111,0077,200,9999,2222,0197"
    QUOTATIONS_MAX_LINES: int = 3000
    # Seconds per warehouse query of the quoter (the pool default is DWH_COMMAND_TIMEOUT).
    QUOTATIONS_DWH_TIMEOUT_SECONDS: float = 30.0
    # Seconds for a customer's (or business group's) sales history when a quotation is built
    # or refreshed: on a cold cache a customer with many branches passes 30 s (2026-11-19).
    QUOTATIONS_DWH_SALES_TIMEOUT_SECONDS: float = 90.0
    # SIESA company written in the import file (``f_cia``).
    QUOTATIONS_SIESA_COMPANY: str = "001"
    # The main lists, comma separated, exact SIESA codes: only module ``listas-principales``
    # (locked to BI) updates them; ``actualizacion-listas`` takes every other list.
    LIST_UPDATES_MAIN_LISTS: str = "1,001,002,003,004,005,009,1M,10T,10U,11N,10N,1DR,35P"
    # Lists that pay the Coast liquor tax (the rest pay the national one), as SIESA carries
    # it on 2026-11-12. The operation center cannot tell it: list 009 pays the national one.
    LIQUOR_TAX_COAST_LISTS: str = "004,11N,22N,36J,46V"
    # Lists the liquor tax screen leaves out (2026-11-25): not in the national and Coast
    # values, what does not add up, nor the files of a bulk change.
    LIQUOR_TAX_EXCLUDED_LISTS: str = "25,EMP,PRM"

    # Commercial map (mapa-comercial): the monthly prospects workbook and road routing through
    # openrouteservice (HeiGIT's free plan: 2,000 routes a day, 50 points each, no card). An
    # empty key, or ROUTING_PROVIDER=none, saves routes in straight lines.
    TERRITORY_MAX_UPLOAD_MB: int = 10
    ROUTING_PROVIDER: str = "openrouteservice"
    ROUTING_API_KEY: SecretStr = SecretStr("")
    ROUTING_DIRECTIONS_URL: str = (
        "https://api.heigit.org/openrouteservice/v2/directions/driving-car/geojson"
    )
    ROUTING_OPTIMIZATION_URL: str = "https://api.heigit.org/vroom/v0"
    ROUTING_TIMEOUT_SECONDS: float = 20.0
    # Stops per route: the origin plus these must fit the plan's 50 points.
    ROUTING_MAX_STOPS: int = 48

    # Microsoft Graph mail (application permissions, no mailbox passwords). The
    # app registration is separate from the SSO one; scope it to the mailboxes
    # with an Exchange Application Access Policy.
    MAIL_INTAKE_ENABLED: bool = False
    # Empty falls back to ENTRA_TENANT_ID.
    MAIL_GRAPH_TENANT_ID: str = ""
    MAIL_GRAPH_CLIENT_ID: str = ""
    MAIL_GRAPH_CLIENT_SECRET: SecretStr = SecretStr("")
    # Mailbox whose inbox becomes PQRSF cases; its replies leave from it too.
    MAIL_PQRSF_INBOX: str = "pqrsf@jdh.com.co"
    # Extra addresses (comma-separated) whose mail never opens a case.
    MAIL_IGNORED_SENDERS: str = "info@jdh.com.co"
    # ISO date-time. On the first sync only mail received from then on opens cases;
    # empty means "from the moment it is switched on" (the old inbox is left alone).
    MAIL_INTAKE_SINCE: str = ""
    # False: the mailbox only follows cases that already exist (an answer from the client or
    # the supplier joins its case by the code in the subject); any other email is ignored.
    # True also opens cases from template emails.
    MAIL_INTAKE_OPEN_CASES: bool = False
    # Comma-separated domains whose addresses may be copied (CC) on a reply from a case.
    MAIL_CC_DOMAINS: str = "jdh.com.co"
    # Optional mailbox nobody reads, for a supplier's answer passed on to the customer (the
    # Graph app needs Mail.Send on it). Empty sends it from MAIL_PQRSF_INBOX; answers to it
    # are left out of the platform either way.
    MAIL_NOREPLY_SENDER: str = ""
    MAIL_POLL_INTERVAL_SECONDS: int = 120
    MAIL_MAX_ATTEMPTS: int = 5
    MAIL_MAX_ATTACHMENTS: int = 10
    MAIL_MAX_ATTACHMENT_MB: int = 10
    MAIL_MAX_TOTAL_ATTACHMENT_MB: int = 25
    MAIL_ATTACHMENT_EXTENSIONS: str = "pdf,doc,docx,xls,xlsx,csv,txt,ppt,pptx,png,jpg,jpeg,webp"

    # Data warehouse monitoring (TI → Monitoreo → Datawarehouse): a background loop copies
    # the ``monitoreo`` schema over the DWH_* connection; the screens read the copy.
    DWH_MONITORING_SYNC_ENABLED: bool = False
    DWH_MONITORING_SYNC_INTERVAL_SECONDS: int = 600

    # Background jobs (master syncs) started when the DWH sequences publish fresh data:
    # the loop reads monitoreo.secuencias every JOBS_DWH_POLL_SECONDS; at JOBS_FALLBACK_AT
    # (local time) a job the DWH did not trigger that day runs anyway.
    JOBS_ENABLED: bool = False
    JOBS_DWH_POLL_SECONDS: int = 60
    JOBS_FALLBACK_AT: str = "10:00"
    JOBS_TIMEZONE: str = "America/Bogota"
    # Longest wait for a reloading sequence before a job gives up.
    JOBS_WAIT_FOR_DWH_SECONDS: int = 1800

    # Publication to the DWH (``plataforma`` schema): every change is queued in ``dwh_outbox``
    # in its own transaction; with DWH_PUBLISH_ENABLED a background loop sends it with the
    # writer role below (its own small pool, never the read-only DWH_* user). Off, the queue
    # keeps growing and is sent when it is turned on.
    DWH_PUBLISH_ENABLED: bool = False
    DWH_WRITER_HOST: str = ""
    DWH_WRITER_PORT: int = 5432
    # Empty: DWH_DATABASE.
    DWH_WRITER_DATABASE: str = ""
    DWH_WRITER_USER: str = ""
    DWH_WRITER_PASSWORD: SecretStr = SecretStr("")
    # require | verify-ca | verify-full | disable (local tests only).
    DWH_WRITER_SSLMODE: str = "require"
    DWH_WRITER_POOL_SIZE: int = 2
    DWH_WRITER_STATEMENT_TIMEOUT_SECONDS: int = 60
    DWH_WRITER_LOCK_TIMEOUT_SECONDS: int = 10
    # Writer of the ``externo`` schema (2026-11-27, role ``svc_plataforma_externo``): the
    # platform owns ``externo.equipo`` (the team master of the rep master). Its own set,
    # separate from DWH_WRITER_* (``svc_plataforma_apoyos``, schema ``plataforma``). Direct to
    # 5432 (PgBouncer is for readers only); the role allows at most 5 connections. Empty host:
    # teams created in the platform wait in ``vendor_master_teams`` until an upload loads them.
    DWH_EXTERNO_WRITER_HOST: str = ""
    DWH_EXTERNO_WRITER_PORT: int = 5432
    # Empty: DWH_DATABASE.
    DWH_EXTERNO_WRITER_DATABASE: str = ""
    DWH_EXTERNO_WRITER_USER: str = ""
    DWH_EXTERNO_WRITER_PASSWORD: SecretStr = SecretStr("")
    DWH_EXTERNO_WRITER_SSLMODE: str = "require"
    DWH_EXTERNO_WRITER_POOL_SIZE: int = 2
    # The company of the rep master's teams (``externo.equipo.id_cia``; every team is 1).
    VENDOR_MASTER_COMPANY_ID: int = 1
    DWH_PUBLISH_POLL_SECONDS: int = 10
    DWH_PUBLISH_BATCH_SIZE: int = 1000
    # Attempts of an event the DWH rejects before it is set aside as failed.
    DWH_PUBLISH_MAX_ATTEMPTS: int = 12
    # The DWH's quiet hours (no ETL, measured 2026-11): loads writing more than
    # DWH_PUBLISH_DEFER_OVER_ROWS supports are published from DWH_PUBLISH_QUIET_START.
    DWH_PUBLISH_QUIET_START: str = "18:00"
    DWH_PUBLISH_QUIET_END: str = "03:00"
    DWH_PUBLISH_DEFER_OVER_ROWS: int = 5000
    # Daily comparison with the DWH that queues again what it lacks.
    DWH_PUBLISH_RECONCILE_AT: str = "19:00"
    DWH_PUBLISH_TIMEZONE: str = "America/Bogota"

    # Application monitoring (TI → Monitoreo → Aplicativos): a background loop requests the
    # health endpoint and the UI of every registered platform; checks older than the
    # retention are purged.
    APP_MONITORING_ENABLED: bool = False
    APP_MONITORING_INTERVAL_SECONDS: int = 60
    APP_MONITORING_RETENTION_DAYS: int = 30

    # Notifications of the general view (the bell): Strapi ingests each publication with
    # this shared secret (empty = ingestion off); a loop sends the scheduled ones.
    NOTIFICATIONS_INGEST_SECRET: SecretStr = SecretStr("")
    NOTIFICATIONS_DISPATCH_ENABLED: bool = False
    NOTIFICATIONS_DISPATCH_INTERVAL_SECONDS: int = 60
    NOTIFICATIONS_TIMEZONE: str = "America/Bogota"
    # Live bells (WS /notifications/live): off refuses the sockets (the UI falls back to
    # polling the count); a socket per tab, at most MAX_PER_USER per user and process, closed
    # after IDLE_SECONDS without a ping (the client pings every PING_SECONDS). HANDSHAKES caps
    # the sockets that query the database at once (the pool is 5 + 10).
    NOTIFICATIONS_LIVE_ENABLED: bool = True
    NOTIFICATIONS_LIVE_MAX_PER_USER: int = 8
    NOTIFICATIONS_LIVE_IDLE_SECONDS: int = 60
    NOTIFICATIONS_LIVE_PING_SECONDS: int = 25
    NOTIFICATIONS_LIVE_HANDSHAKES: int = 10
    # Web Push (VAPID). Off while any of the three is empty.
    PUSH_VAPID_PUBLIC_KEY: str = ""
    PUSH_VAPID_PRIVATE_KEY: SecretStr = SecretStr("")
    PUSH_VAPID_SUBJECT: str = ""

    # Where the project manager is on is set per area in the panel (area_modules).
    # A live connection without a ping for this long leaves the presence list.
    PROJECTS_PRESENCE_TTL_SECONDS: int = 45

    @computed_field  # type: ignore[prop-decorator]
    @property
    def APP_ENV(self) -> str:
        """Compatibility alias used by startup logs and integrations."""

        return self.ENVIRONMENT.value

    @computed_field  # type: ignore[prop-decorator]
    @property
    def docs_enabled(self) -> bool:
        """Only expose OpenAPI and interactive docs outside production."""

        return self.ENVIRONMENT is not Environment.PROD

    @computed_field  # type: ignore[prop-decorator]
    @property
    def debug_enabled(self) -> bool:
        """Debug is opt-in and never enabled implicitly in production."""

        return self.DEBUG and self.ENVIRONMENT is not Environment.PROD

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cors_origins(self) -> list[str]:
        """Return normalized CORS origins."""

        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @model_validator(mode="after")
    def validate_auth_settings(self) -> "Settings":
        """Reject unsafe or incomplete authentication mode combinations."""

        if self.AUTH_COOKIE_SAMESITE not in {"lax", "strict", "none"}:
            raise ValueError("AUTH_COOKIE_SAMESITE must be lax, strict, or none")
        if self.AUTH_COOKIE_SAMESITE == "none" and not self.auth_cookie_secure:
            raise ValueError("SameSite=None cookies require AUTH_COOKIE_SECURE=true")
        if self.AUTH_DEV_BYPASS and self.ENVIRONMENT is not Environment.DEV:
            raise ValueError("AUTH_DEV_BYPASS is only allowed in the dev environment")
        if self.ENVIRONMENT is Environment.PROD and self.AUTH_COOKIE_SECURE is False:
            raise ValueError("AUTH_COOKIE_SECURE=false is not allowed in production")
        return self

    @model_validator(mode="after")
    def validate_mail_settings(self) -> "Settings":
        """Reject a switched-on mail intake that cannot authenticate or has a bad start date."""

        if self.MAIL_INTAKE_SINCE.strip():
            try:
                datetime.fromisoformat(self.MAIL_INTAKE_SINCE.strip())
            except ValueError as exc:
                raise ValueError("MAIL_INTAKE_SINCE must be an ISO date-time") from exc
        if (self.MAIL_INTAKE_ENABLED or self.PQRSF_NOTIFICATIONS_ENABLED) and not (
            (self.MAIL_GRAPH_TENANT_ID or self.ENTRA_TENANT_ID)
            and self.MAIL_GRAPH_CLIENT_ID
            and self.MAIL_GRAPH_CLIENT_SECRET.get_secret_value()
        ):
            raise ValueError(
                "MAIL_INTAKE_ENABLED and PQRSF_NOTIFICATIONS_ENABLED need a tenant, "
                "MAIL_GRAPH_CLIENT_ID and MAIL_GRAPH_CLIENT_SECRET"
            )
        return self

    @model_validator(mode="after")
    def validate_directory_settings(self) -> "Settings":
        """Reject a switched-on directory sync that cannot authenticate or has a bad time."""

        try:
            _ = self.directory_sync_at
        except ValueError as exc:
            raise ValueError("DIRECTORY_SYNC_AT must be HH:MM") from exc
        try:
            ZoneInfo(self.DIRECTORY_SYNC_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("DIRECTORY_SYNC_TIMEZONE must be an IANA timezone") from exc
        if self.DIRECTORY_SYNC_BATCH_SIZE < 1:
            raise ValueError("DIRECTORY_SYNC_BATCH_SIZE must be positive")
        if self.DIRECTORY_SYNC_ENABLED and not self.directory_graph_configured:
            raise ValueError(
                "DIRECTORY_SYNC_ENABLED needs a tenant, DIRECTORY_GRAPH_CLIENT_ID and "
                "DIRECTORY_GRAPH_CLIENT_SECRET"
            )
        return self

    @property
    def directory_sync_at(self) -> time:
        """Local time of the daily directory sync."""

        return time.fromisoformat(self.DIRECTORY_SYNC_AT.strip())

    @property
    def jobs_fallback_at(self) -> time:
        """Local time of the daily fallback of the jobs."""

        return time.fromisoformat(self.JOBS_FALLBACK_AT.strip())

    @model_validator(mode="after")
    def validate_jobs_settings(self) -> "Settings":
        """Reject a bad fallback time, timezone or interval for the jobs."""

        try:
            _ = self.jobs_fallback_at
        except ValueError as exc:
            raise ValueError("JOBS_FALLBACK_AT must be HH:MM") from exc
        try:
            ZoneInfo(self.JOBS_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("JOBS_TIMEZONE must be an IANA timezone") from exc
        if self.JOBS_DWH_POLL_SECONDS < 10:
            raise ValueError("JOBS_DWH_POLL_SECONDS must be at least 10")
        if self.MASTERS_REFRESH_POLL_SECONDS < 15:
            raise ValueError("MASTERS_REFRESH_POLL_SECONDS must be at least 15")
        if self.MASTERS_REFRESH_MAX_HOURS <= 0:
            raise ValueError("MASTERS_REFRESH_MAX_HOURS must be positive")
        return self

    @property
    def dwh_publish_quiet_start(self) -> time:
        """Local time the DWH's quiet hours start (big loads are published from then)."""

        return time.fromisoformat(self.DWH_PUBLISH_QUIET_START.strip())

    @property
    def dwh_publish_quiet_end(self) -> time:
        """Local time the DWH's quiet hours end (the reconciliation runs inside them)."""

        return time.fromisoformat(self.DWH_PUBLISH_QUIET_END.strip())

    @property
    def dwh_publish_reconcile_at(self) -> time:
        """Local time of the daily reconciliation with the DWH."""

        return time.fromisoformat(self.DWH_PUBLISH_RECONCILE_AT.strip())

    @model_validator(mode="after")
    def validate_dwh_publish_settings(self) -> "Settings":
        """Reject bad times, timezone, batch or attempts of the DWH publication."""

        for name in (
            "DWH_PUBLISH_QUIET_START",
            "DWH_PUBLISH_QUIET_END",
            "DWH_PUBLISH_RECONCILE_AT",
        ):
            try:
                time.fromisoformat(getattr(self, name).strip())
            except ValueError as exc:
                raise ValueError(f"{name} must be HH:MM") from exc
        try:
            ZoneInfo(self.DWH_PUBLISH_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("DWH_PUBLISH_TIMEZONE must be an IANA timezone") from exc
        if not 1 <= self.DWH_PUBLISH_BATCH_SIZE <= 5000:
            raise ValueError("DWH_PUBLISH_BATCH_SIZE must be between 1 and 5000")
        if not 1 <= self.DWH_WRITER_POOL_SIZE <= 5:
            raise ValueError("DWH_WRITER_POOL_SIZE must be between 1 and 5 (the role allows 5)")
        if not 1 <= self.DWH_EXTERNO_WRITER_POOL_SIZE <= 5:
            raise ValueError(
                "DWH_EXTERNO_WRITER_POOL_SIZE must be between 1 and 5 (the role allows 5)"
            )
        if self.DWH_PUBLISH_MAX_ATTEMPTS < 1 or self.DWH_PUBLISH_POLL_SECONDS < 1:
            raise ValueError("DWH_PUBLISH_MAX_ATTEMPTS and DWH_PUBLISH_POLL_SECONDS must be > 0")
        return self

    @property
    def directory_graph_configured(self) -> bool:
        """Whether the directory has the credentials to read Graph."""

        return bool(
            (self.DIRECTORY_GRAPH_TENANT_ID or self.ENTRA_TENANT_ID)
            and self.DIRECTORY_GRAPH_CLIENT_ID
            and self.DIRECTORY_GRAPH_CLIENT_SECRET.get_secret_value()
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def mail_intake_since(self) -> datetime | None:
        """First-sync cutoff as an aware datetime (UTC when written without offset)."""

        text = self.MAIL_INTAKE_SINCE.strip()
        if not text:
            return None
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def auth_cookie_secure(self) -> bool:
        """Use secure cookies in production and when explicitly requested."""

        return (
            self.ENVIRONMENT is Environment.PROD
            if self.AUTH_COOKIE_SECURE is None
            else self.AUTH_COOKIE_SECURE
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def entra_authority(self) -> str:
        """Return the single-tenant Entra authority the OAuth endpoints hang from.

        ``{authority}/oauth2/v2.0/authorize`` and ``/token``; the issuer of the tokens is
        the one that ends in ``/v2.0`` (``entra_issuer``).
        """

        tenant = self.ENTRA_TENANT_ID or "organizations"
        return f"https://login.microsoftonline.com/{tenant}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def entra_issuer(self) -> str:
        """Return the issuer expected in v2 access tokens."""

        tenant = self.ENTRA_TENANT_ID or "organizations"
        return f"https://login.microsoftonline.com/{tenant}/v2.0"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def entra_api_audience(self) -> str:
        """Use the API application ID URI, defaulting to the client ID."""

        return self.ENTRA_API_AUDIENCE or self.ENTRA_CLIENT_ID

    def container_config(self) -> dict[str, dict[str, object]]:
        """Return the subset consumed by dependency providers."""

        return {
            "database": {
                "url": self.DATABASE_URL.get_secret_value(),
                "pool_size": self.DATABASE_POOL_SIZE,
                "max_overflow": self.DATABASE_MAX_OVERFLOW,
                "pool_timeout": self.DATABASE_POOL_TIMEOUT,
                "connect_timeout": self.DATABASE_CONNECT_TIMEOUT_SECONDS,
            },
            "data_provider": {
                "enabled": self.DWH_ENABLED,
                "provider_name": self.DWH_PROVIDER,
                "host": self.DWH_HOST,
                "port": self.DWH_PORT,
                "database": self.DWH_DATABASE,
                "user": self.DWH_USER,
                "password": self.DWH_PASSWORD.get_secret_value(),
                "schema": self.DWH_SCHEMA,
                "clients_view": self.DWH_CLIENTS_VIEW,
                "min_size": self.DWH_POOL_MIN_SIZE,
                "max_size": self.DWH_POOL_MAX_SIZE,
                "connect_timeout": self.DWH_CONNECT_TIMEOUT_SECONDS,
                "command_timeout": self.DWH_COMMAND_TIMEOUT_SECONDS,
                "cursor_secret": self.DWH_CURSOR_SECRET.get_secret_value()
                or f"{self.APP_NAME}:{self.DWH_PROVIDER}",
            },
            "redis": {
                "url": self.REDIS_URL.get_secret_value(),
                "key_prefix": self.REDIS_KEY_PREFIX,
                "default_ttl": self.REDIS_DEFAULT_TTL_SECONDS,
                "connect_timeout": self.REDIS_CONNECT_TIMEOUT_SECONDS,
            },
            "s3": {
                "endpoint_url": self.S3_ENDPOINT_URL,
                "region": self.S3_REGION,
                "access_key_id": self.S3_ACCESS_KEY_ID,
                "secret_access_key": self.S3_SECRET_ACCESS_KEY.get_secret_value(),
                "bucket": self.S3_BUCKET,
                "connect_timeout": self.S3_CONNECT_TIMEOUT_SECONDS,
                "public_endpoint_url": self.S3_PUBLIC_ENDPOINT_URL,
            },
            "gotenberg": {
                "url": self.GOTENBERG_URL,
                "timeout": self.GOTENBERG_TIMEOUT_SECONDS,
            },
            "documents": {
                "max_upload_bytes": self.DOCUMENTS_MAX_UPLOAD_MB * 1024 * 1024,
                "allowed_extensions": _split_lower(self.DOCUMENTS_ALLOWED_EXTENSIONS),
                "download_url_ttl": self.DOCUMENTS_DOWNLOAD_URL_TTL_SECONDS,
            },
            "pqrsf": {
                "max_attachments": self.PQRSF_MAX_ATTACHMENTS,
                "max_attachment_bytes": self.PQRSF_MAX_ATTACHMENT_MB * 1024 * 1024,
                "max_total_attachment_bytes": self.PQRSF_MAX_TOTAL_ATTACHMENT_MB * 1024 * 1024,
                "max_image_pixels": self.PQRSF_MAX_IMAGE_PIXELS,
                "max_videos": self.PQRSF_MAX_VIDEOS,
                "max_video_bytes": self.PQRSF_MAX_VIDEO_MB * 1024 * 1024,
                "clamav_host": self.PQRSF_CLAMAV_HOST,
                "clamav_port": self.PQRSF_CLAMAV_PORT,
                "clamav_timeout": self.PQRSF_CLAMAV_TIMEOUT_SECONDS,
                "manager_area_slug": self.PQRSF_MANAGER_AREA_SLUG,
                "timezone": self.PQRSF_TIMEZONE,
                "holidays_country": self.PQRSF_HOLIDAYS_COUNTRY,
                "holidays_api_url": self.PQRSF_HOLIDAYS_API_URL,
                "notifications_enabled": self.PQRSF_NOTIFICATIONS_ENABLED,
                "ui_base_url": self.PQRSF_UI_BASE_URL,
                "notify_redirect": self.PQRSF_NOTIFY_REDIRECT,
                "data_policy_url": self.PQRSF_DATA_POLICY_URL,
                "feedback_replies_per_email": self.PQRSF_FEEDBACK_REPLIES_PER_EMAIL_PER_DAY,
                "certificates_area_slug": self.PQRSF_CERTIFICATES_AREA_SLUG,
                "document_emails_per_address": self.PQRSF_DOCUMENT_EMAILS_PER_ADDRESS_PER_DAY,
                "document_email_max_bytes": self.PQRSF_DOCUMENT_EMAIL_MAX_MB * 1024 * 1024,
            },
            "mail": {
                "tenant_id": self.MAIL_GRAPH_TENANT_ID or self.ENTRA_TENANT_ID,
                "client_id": self.MAIL_GRAPH_CLIENT_ID,
                "client_secret": self.MAIL_GRAPH_CLIENT_SECRET.get_secret_value(),
                "pqrsf_inbox": self.MAIL_PQRSF_INBOX,
                "since": self.mail_intake_since,
                "open_cases": self.MAIL_INTAKE_OPEN_CASES,
                "cc_domains": _split_lower(self.MAIL_CC_DOMAINS),
                "noreply_sender": self.MAIL_NOREPLY_SENDER.strip().lower(),
                "ignored_senders": _split_lower(self.MAIL_IGNORED_SENDERS),
                "max_attempts": self.MAIL_MAX_ATTEMPTS,
                "max_attachments": self.MAIL_MAX_ATTACHMENTS,
                "max_attachment_bytes": self.MAIL_MAX_ATTACHMENT_MB * 1024 * 1024,
                "max_total_attachment_bytes": self.MAIL_MAX_TOTAL_ATTACHMENT_MB * 1024 * 1024,
                "attachment_extensions": _split_lower(self.MAIL_ATTACHMENT_EXTENSIONS),
            },
            "supplier_supports": {
                "manager_area_slug": self.SUPPLIER_SUPPORTS_MANAGER_AREA_SLUG,
                "max_upload_bytes": self.SUPPLIER_SUPPORTS_MAX_UPLOAD_MB * 1024 * 1024,
                "max_bulk_rows": self.SUPPLIER_SUPPORTS_MAX_BULK_ROWS,
                "documents_area_slug": self.SUPPLIER_SUPPORTS_DOCUMENTS_AREA_SLUG,
                "documents_folder": self.SUPPLIER_SUPPORTS_DOCUMENTS_FOLDER,
                "max_attach_supports": self.SUPPLIER_SUPPORTS_MAX_ATTACH_SUPPORTS,
                "admins_decide_emails": _split_lower(self.INTERNAL_REQUESTS_ADMINS_DECIDE_EMAILS),
                "approver_area_slug": self.INTERNAL_REQUESTS_APPROVER_AREA_SLUG,
                "reviewer_emails": _split_lower(self.INTERNAL_REQUESTS_REVIEWER_EMAILS),
            },
            "sig_formats": {
                "area_slug": self.SIG_FORMATS_AREA_SLUG,
            },
            "masters_sync": {
                "batch_size": self.MASTERS_SYNC_BATCH_SIZE,
            },
            "masters": {
                "dwh_query_timeout": self.MASTERS_DWH_QUERY_TIMEOUT_SECONDS,
                "dwh_max_concurrent": self.MASTERS_DWH_MAX_CONCURRENT,
            },
            "product_margins": {
                "max_upload_bytes": self.PRODUCT_MARGINS_MAX_UPLOAD_MB * 1024 * 1024,
            },
            "costs": {
                "max_range_days": self.COSTS_ENTRIES_MAX_RANGE_DAYS,
                "cache_seconds": self.COSTS_ENTRIES_CACHE_SECONDS,
                "dwh_timeout": self.COSTS_DWH_TIMEOUT_SECONDS,
                "sync_days": self.COSTS_NOVELTIES_SYNC_DAYS,
                "start_date": self.COSTS_NOVELTIES_START_DATE,
                "credit_note_max_bytes": self.COSTS_CREDIT_NOTE_MAX_MB * 1024 * 1024,
                "credit_note_extensions": _split_lower(self.COSTS_CREDIT_NOTE_EXTENSIONS),
                "increases_max_upload_bytes": self.COSTS_INCREASES_MAX_UPLOAD_MB * 1024 * 1024,
                "area_slug": self.COSTS_AREA_SLUG,
                "support_max_bytes": self.COSTS_INCREASE_SUPPORT_MAX_MB * 1024 * 1024,
                "support_extensions": _split_lower(self.COSTS_INCREASE_SUPPORT_EXTENSIONS),
            },
            "service_level": {
                "dwh_view": self.SERVICE_LEVEL_DWH_VIEW,
                "dwh_timeout": self.SERVICE_LEVEL_DWH_TIMEOUT_SECONDS,
                "sync_days": self.SERVICE_LEVEL_SYNC_DAYS,
                "start_date": self.SERVICE_LEVEL_START_DATE,
                "backfill_months": self.SERVICE_LEVEL_BACKFILL_MONTHS,
                "document_types": tuple(
                    kind.strip().upper()
                    for kind in self.SERVICE_LEVEL_DOCUMENT_TYPES.split(",")
                    if kind.strip()
                ),
                "max_upload_bytes": self.SERVICE_LEVEL_MAX_UPLOAD_MB * 1024 * 1024,
                "max_range_days": self.SERVICE_LEVEL_MAX_RANGE_DAYS,
                "abcd_cuts": self.SERVICE_LEVEL_ABCD_CUTS,
                "abcd_months": self.SERVICE_LEVEL_ABCD_MONTHS,
                "bands": self.SERVICE_LEVEL_BANDS,
            },
            "supplier_service_level": {
                "dwh_view": self.SUPPLIER_SERVICE_LEVEL_DWH_VIEW,
                "entries_view": self.SUPPLIER_SERVICE_LEVEL_ENTRIES_VIEW,
                "dwh_timeout": self.SUPPLIER_SERVICE_LEVEL_DWH_TIMEOUT_SECONDS,
                "sync_days": self.SUPPLIER_SERVICE_LEVEL_SYNC_DAYS,
                "orders_days": self.SUPPLIER_SERVICE_LEVEL_ORDERS_DAYS,
                "start_date": self.SUPPLIER_SERVICE_LEVEL_START_DATE,
                "backfill_months": self.SUPPLIER_SERVICE_LEVEL_BACKFILL_MONTHS,
                "document_types": tuple(
                    kind.strip().upper()
                    for kind in self.SUPPLIER_SERVICE_LEVEL_DOCUMENT_TYPES.split(",")
                    if kind.strip()
                ),
                "max_range_days": self.SUPPLIER_SERVICE_LEVEL_MAX_RANGE_DAYS,
                "business_days": self.SUPPLIER_SERVICE_LEVEL_BUSINESS_DAYS,
                "abcd_cuts": self.SUPPLIER_SERVICE_LEVEL_ABCD_CUTS,
            },
            "inventory": {
                "dwh_timeout": self.INVENTORY_DWH_TIMEOUT_SECONDS,
                "cache_seconds": self.INVENTORY_CACHE_SECONDS,
                "default_window_days": self.INVENTORY_DEFAULT_WINDOW_DAYS,
                "max_window_days": self.INVENTORY_MAX_WINDOW_DAYS,
                "default_overstock_days": self.INVENTORY_DEFAULT_OVERSTOCK_DAYS,
            },
            "purchases": {
                "entries_cache_seconds": self.PURCHASES_ENTRIES_CACHE_SECONDS,
            },
            "sales": {
                "start_date": self.SALES_START_DATE,
                "months_per_run": self.SALES_MONTHS_PER_RUN,
                "dwh_timeout": self.SALES_DWH_TIMEOUT_SECONDS,
                "max_range_days": self.SALES_MAX_RANGE_DAYS,
            },
            "support_settlements": {
                "dwh_timeout": self.SUPPORT_SETTLEMENTS_DWH_TIMEOUT_SECONDS,
                "start_period": self.SUPPORT_SETTLEMENTS_START_PERIOD,
            },
            "commercial_budget": {
                "start_period": self.COMMERCIAL_BUDGET_START_PERIOD,
                "backfill_months": self.COMMERCIAL_BUDGET_BACKFILL_MONTHS,
                "dwh_timeout": self.COMMERCIAL_BUDGET_DWH_TIMEOUT_SECONDS,
                "max_upload_bytes": self.COMMERCIAL_BUDGET_MAX_UPLOAD_MB * 1024 * 1024,
                "leader_area_slugs": _split_lower(self.COMMERCIAL_BUDGET_LEADER_AREA_SLUGS),
                "dwh_platform_url": self.DWH_PLATFORM_URL,
                "dwh_platform_api_key": self.DWH_PLATFORM_API_KEY.get_secret_value(),
                "dwh_platform_timeout": self.DWH_PLATFORM_TIMEOUT_SECONDS,
                "vendor_master_max_upload_bytes": self.VENDOR_MASTER_MAX_UPLOAD_MB * 1024 * 1024,
                "company_id": self.VENDOR_MASTER_COMPANY_ID,
                "externo_writer": {
                    "host": self.DWH_EXTERNO_WRITER_HOST,
                    "port": self.DWH_EXTERNO_WRITER_PORT,
                    "database": self.DWH_EXTERNO_WRITER_DATABASE or self.DWH_DATABASE,
                    "user": self.DWH_EXTERNO_WRITER_USER,
                    "password": self.DWH_EXTERNO_WRITER_PASSWORD.get_secret_value(),
                    "ssl": self.DWH_EXTERNO_WRITER_SSLMODE,
                    "pool_size": self.DWH_EXTERNO_WRITER_POOL_SIZE,
                },
            },
            "order_validation": {
                "manager_area_slug": self.ORDER_VALIDATION_MANAGER_AREA_SLUG,
                "max_upload_bytes": self.ORDER_VALIDATION_MAX_UPLOAD_MB * 1024 * 1024,
                "max_lines": self.ORDER_VALIDATION_MAX_LINES,
                "max_points_below_target": self.ORDER_VALIDATION_MAX_POINTS_BELOW_TARGET / 100,
                "tolerance_min_order_margin": self.ORDER_VALIDATION_TOLERANCE_MIN_ORDER_MARGIN
                / 100,
                "tolerance_max_lines": self.ORDER_VALIDATION_TOLERANCE_MAX_LINES,
            },
            "quotations": {
                "manager_area_slug": self.QUOTATIONS_MANAGER_AREA_SLUG,
                "approver_area_slug": self.QUOTATIONS_APPROVER_AREA_SLUG,
                "call_center_area_slug": self.QUOTATIONS_CALL_CENTER_AREA_SLUG,
                "max_points_below_target": self.QUOTATIONS_MAX_POINTS_BELOW_TARGET / 100,
                "cost_convergence": self.QUOTATIONS_COST_CONVERGENCE_PCT / 100,
                "internal_accounts": self.sales_internal_accounts,
                "max_lines": self.QUOTATIONS_MAX_LINES,
                "dwh_timeout": self.QUOTATIONS_DWH_TIMEOUT_SECONDS,
                "dwh_sales_timeout": self.QUOTATIONS_DWH_SALES_TIMEOUT_SECONDS,
                "siesa_company": self.QUOTATIONS_SIESA_COMPANY,
                "main_lists": tuple(
                    code.strip() for code in self.LIST_UPDATES_MAIN_LISTS.split(",") if code.strip()
                ),
                "coast_lists": tuple(
                    code.strip() for code in self.LIQUOR_TAX_COAST_LISTS.split(",") if code.strip()
                ),
                "liquor_excluded_lists": tuple(
                    code.strip()
                    for code in self.LIQUOR_TAX_EXCLUDED_LISTS.split(",")
                    if code.strip()
                ),
            },
            "territory": {
                "max_upload_bytes": self.TERRITORY_MAX_UPLOAD_MB * 1024 * 1024,
                "routing_provider": self.ROUTING_PROVIDER,
                "routing_api_key": self.ROUTING_API_KEY.get_secret_value(),
                "routing_directions_url": self.ROUTING_DIRECTIONS_URL,
                "routing_optimization_url": self.ROUTING_OPTIMIZATION_URL,
                "routing_timeout": self.ROUTING_TIMEOUT_SECONDS,
                "routing_max_stops": max(2, min(self.ROUTING_MAX_STOPS, 48)),
            },
            "dwh_monitoring": {
                "sync_enabled": self.DWH_MONITORING_SYNC_ENABLED,
                "sync_interval": self.DWH_MONITORING_SYNC_INTERVAL_SECONDS,
            },
            "masters_refresh": {
                "enabled": self.MASTERS_REFRESH_ENABLED,
                "url": self.DWH_PLATFORM_URL,
                "api_key": self.DWH_PLATFORM_API_KEY.get_secret_value(),
                "timeout": self.MASTERS_REFRESH_TIMEOUT_SECONDS,
                "max_hours": self.MASTERS_REFRESH_MAX_HOURS,
                "area_slug": self.MASTERS_REFRESH_AREA_SLUG,
            },
            "jobs": {
                "enabled": self.JOBS_ENABLED,
                "poll_seconds": self.JOBS_DWH_POLL_SECONDS,
                "fallback_at": self.jobs_fallback_at,
                "timezone": self.JOBS_TIMEZONE,
                "wait_for_dwh": self.JOBS_WAIT_FOR_DWH_SECONDS,
            },
            "dwh_publish": {
                "enabled": self.DWH_PUBLISH_ENABLED,
                "host": self.DWH_WRITER_HOST,
                "port": self.DWH_WRITER_PORT,
                "database": self.DWH_WRITER_DATABASE or self.DWH_DATABASE,
                "user": self.DWH_WRITER_USER,
                "password": self.DWH_WRITER_PASSWORD.get_secret_value(),
                "ssl": self.DWH_WRITER_SSLMODE,
                "pool_size": self.DWH_WRITER_POOL_SIZE,
                "statement_timeout_ms": self.DWH_WRITER_STATEMENT_TIMEOUT_SECONDS * 1000,
                "lock_timeout_ms": self.DWH_WRITER_LOCK_TIMEOUT_SECONDS * 1000,
                "configured": bool(self.DWH_WRITER_HOST and self.DWH_WRITER_USER),
                "batch_size": self.DWH_PUBLISH_BATCH_SIZE,
                "max_attempts": self.DWH_PUBLISH_MAX_ATTEMPTS,
                "poll_seconds": self.DWH_PUBLISH_POLL_SECONDS,
                "quiet_start": self.dwh_publish_quiet_start,
                "quiet_end": self.dwh_publish_quiet_end,
                "defer_over_rows": self.DWH_PUBLISH_DEFER_OVER_ROWS,
                "timezone": self.DWH_PUBLISH_TIMEZONE,
            },
            "app_monitoring": {
                "enabled": self.APP_MONITORING_ENABLED,
                "interval": self.APP_MONITORING_INTERVAL_SECONDS,
                "retention_days": self.APP_MONITORING_RETENTION_DAYS,
            },
            "projects": {
                "presence_ttl": self.PROJECTS_PRESENCE_TTL_SECONDS,
            },
            "notifications": {
                "timezone": self.NOTIFICATIONS_TIMEZONE,
                "vapid_public_key": self.PUSH_VAPID_PUBLIC_KEY,
                "vapid_private_key": self.PUSH_VAPID_PRIVATE_KEY.get_secret_value(),
                "vapid_subject": self.PUSH_VAPID_SUBJECT,
                "live_enabled": self.NOTIFICATIONS_LIVE_ENABLED,
                "live_max_per_user": self.NOTIFICATIONS_LIVE_MAX_PER_USER,
                "live_idle_seconds": self.NOTIFICATIONS_LIVE_IDLE_SECONDS,
                "live_ping_seconds": self.NOTIFICATIONS_LIVE_PING_SECONDS,
                "live_handshakes": self.NOTIFICATIONS_LIVE_HANDSHAKES,
            },
            "directory": {
                "tenant_id": self.DIRECTORY_GRAPH_TENANT_ID or self.ENTRA_TENANT_ID,
                "client_id": self.DIRECTORY_GRAPH_CLIENT_ID,
                "client_secret": self.DIRECTORY_GRAPH_CLIENT_SECRET.get_secret_value(),
                # Users are provisioned in the SSO tenant, the one sign-in uses.
                "user_tenant_id": self.ENTRA_TENANT_ID or "development",
                "sync_enabled": self.DIRECTORY_SYNC_ENABLED,
                "sync_at": self.directory_sync_at,
                "timezone": self.DIRECTORY_SYNC_TIMEZONE,
                "catch_up": self.DIRECTORY_SYNC_CATCH_UP,
                "batch_size": self.DIRECTORY_SYNC_BATCH_SIZE,
                "corporate_domains": _split_lower(self.DIRECTORY_CORPORATE_DOMAINS),
            },
            "identity": {
                "tenant_id": self.ENTRA_TENANT_ID,
                "client_id": self.ENTRA_CLIENT_ID,
                "client_secret": self.ENTRA_CLIENT_SECRET.get_secret_value(),
                "api_audience": self.entra_api_audience,
                "api_scope": self.ENTRA_API_SCOPE,
                "redirect_uri": self.ENTRA_REDIRECT_URI,
                "frontend_redirect_uri": self.AUTH_FRONTEND_REDIRECT_URI,
                "dev_bypass": self.AUTH_DEV_BYPASS,
                "dev_user_object_id": self.AUTH_DEV_USER_OBJECT_ID,
                "dev_user_email": self.AUTH_DEV_USER_EMAIL,
                "dev_user_name": self.AUTH_DEV_USER_NAME,
                "dev_seed_analyst_email": self.AUTH_DEV_SEED_ANALYST_EMAIL,
                "dev_seed_tenant_id": self.AUTH_DEV_SEED_TENANT_ID,
                "dev_seed_mock_prefix": self.AUTH_DEV_SEED_MOCK_PREFIX,
                "authority": self.entra_authority,
                "issuer": self.entra_issuer,
                "cookie_domain": self.AUTH_COOKIE_DOMAIN,
                "cookie_samesite": self.AUTH_COOKIE_SAMESITE,
                "cookie_secure": self.auth_cookie_secure,
                "access_cookie_name": self.AUTH_ACCESS_COOKIE_NAME,
                "refresh_cookie_name": self.AUTH_REFRESH_COOKIE_NAME,
                "state_cookie_name": self.AUTH_STATE_COOKIE_NAME,
                "access_cookie_max_age": self.AUTH_ACCESS_COOKIE_MAX_AGE,
                "refresh_cookie_max_age": self.AUTH_REFRESH_COOKIE_MAX_AGE,
                "state_cookie_max_age": self.AUTH_STATE_COOKIE_MAX_AGE,
            },
        }

    def rate_limit_policy(self, profile: str) -> tuple[int, int]:
        """Return the configured ``(limit, window_seconds)`` for a profile.

        Args:
            profile (str): One of ``read``, ``relaxed``, ``strict`` or ``public_global``.

        Returns:
            tuple[int, int]: Maximum requests and window duration.

        Raises:
            ValueError: When the profile is unknown or has invalid values.
        """

        policies = {
            "public_global": (
                self.RATE_LIMIT_PUBLIC_GLOBAL_REQUESTS,
                self.RATE_LIMIT_PUBLIC_GLOBAL_WINDOW_SECONDS,
            ),
            "strict": (self.RATE_LIMIT_STRICT_REQUESTS, self.RATE_LIMIT_STRICT_WINDOW_SECONDS),
            "read": (self.RATE_LIMIT_READ_REQUESTS, self.RATE_LIMIT_READ_WINDOW_SECONDS),
            "relaxed": (
                self.RATE_LIMIT_RELAXED_REQUESTS,
                self.RATE_LIMIT_RELAXED_WINDOW_SECONDS,
            ),
        }
        try:
            limit, window = policies[profile]
        except KeyError as exc:
            raise ValueError(f"Unknown rate limit profile: {profile}") from exc
        if limit < 1 or window < 1:
            raise ValueError(f"Rate limit profile {profile} must be positive")
        return limit, window

    @property
    def trusted_proxy_ips(self) -> frozenset[str]:
        """Return proxy addresses allowed to provide ``X-Forwarded-For``."""

        return frozenset(
            address.strip()
            for address in self.RATE_LIMIT_TRUSTED_PROXY_IPS.split(",")
            if address.strip()
        )

    @property
    def sales_internal_accounts(self) -> frozenset[str]:
        """The seller codes of :attr:`SALES_INTERNAL_ACCOUNTS`, trimmed."""

        return frozenset(
            code.strip() for code in self.SALES_INTERNAL_ACCOUNTS.split(",") if code.strip()
        )

    @property
    def trusted_proxy_networks(self) -> tuple[IPv4Network | IPv6Network, ...]:
        """The trusted proxies as networks: an address is a /32 (or /128), a CIDR a network.

        On the intranet server it is the subnet of the edge Docker network, so Caddy and the
        UI's server rendering both forward the browser's address.
        """

        networks = []
        for entry in self.trusted_proxy_ips:
            try:
                networks.append(ip_network(entry, strict=False))
            except ValueError:
                continue
        return tuple(networks)


def _split_lower(value: str) -> list[str]:
    return [item.strip().lower().lstrip(".") for item in value.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    """Create one settings object per process."""

    return Settings()


settings = get_settings()
