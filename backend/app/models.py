"""Core domain models.

`Application` is the spine of the tracker — every job posting, email thread,
and note hangs off it. `JobListing` holds scraped postings before/after they
are tracked; `Thread`/`Message` are the unified communications feed.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import field_validator
from sqlmodel import Field, Relationship, SQLModel
from sqlalchemy import JSON, Column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ApplicationStage(str, Enum):
    SAVED = "saved"
    APPLIED = "applied"
    # Staffing-only stage: the agency relationship is engaged (they're
    # working roles for you) — "applied" doesn't describe it.
    ACTIVE = "active"
    SCREEN = "screen"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class JobSource(str, Enum):
    INDEED = "indeed"
    LINKEDIN = "linkedin"
    DIRECT = "direct"
    OTHER = "other"


class ApplicationKind(str, Enum):
    """Job application vs staffing-agency engagement — different pipeline
    flow, same linking spine for threads."""

    JOB = "job"
    STAFFING = "staffing"


class MailSource(str, Enum):
    GMAIL = "gmail"
    INDEED_ALERT = "indeed-alert"
    LINKEDIN_ALERT = "linkedin-alert"
    ATS = "ats"
    OTHER = "other"


class MessageDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class ListingStatus(str, Enum):
    NEW = "new"
    SAVED = "saved"
    DISMISSED = "dismissed"
    APPLIED = "applied"
    FILTERED = "filtered"  # auto-filtered by target-location rules


class Application(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company: str = Field(index=True)
    role: str
    source: JobSource = JobSource.OTHER
    stage: ApplicationStage = Field(default=ApplicationStage.SAVED, index=True)
    kind: ApplicationKind = Field(default=ApplicationKind.JOB, index=True)
    url: Optional[str] = None
    location: Optional[str] = None
    notes: Optional[str] = None
    # Resume-match analysis result (JSON): status running/done/error plus
    # requirements verdicts and resume-item relevance. Written by
    # services.ai.analysis as a background task.
    match_analysis: Optional[dict] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Blended resume-match score mirrored from the linked JobListing
    # (joblisting.application_id → application.id) so pipeline cards show
    # fit without a join. Synced wherever listing scores update.
    match_score: Optional[float] = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    threads: list["Thread"] = Relationship(back_populates="application")


class JobListing(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    external_id: Optional[str] = Field(default=None, index=True)
    title: str
    company: str = Field(index=True)
    url: str = Field(unique=True)
    location: Optional[str] = None
    description: Optional[str] = None
    match_score: Optional[float] = None
    # Cached embedding of core_text(description) — avoids re-paying for
    # embeddings on unchanged text across rescoring/polls.
    embedding: Optional[str] = None
    embedding_hash: Optional[str] = None
    score_version: Optional[int] = None
    # Per-component score breakdown (semantic/keywords/domain + weights)
    # behind match_score — powers the ancestry-style detail view.
    match_breakdown: Optional[dict] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Requirements-vs-resume analysis anchored on this listing — same
    # payload shape as Application.match_analysis, populated on demand.
    match_analysis: Optional[dict] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Tailored resume generation state: status running/done/error plus
    # the markdown body once done.
    tailored_resume: Optional[dict] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Cover letter generation state — same payload convention as
    # tailored_resume (status/stage/markdown/resume_fingerprint).
    cover_letter: Optional[dict] = Field(
        default=None, sa_column=Column(JSON)
    )
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_text: Optional[str] = None
    status: ListingStatus = Field(default=ListingStatus.NEW, index=True)
    application_id: Optional[int] = Field(default=None, foreign_key="application.id")
    tracked_org_id: Optional[int] = Field(
        default=None, foreign_key="trackedorg.id", index=True
    )
    first_seen_at: datetime = Field(default_factory=utcnow)
    last_seen_at: datetime = Field(default_factory=utcnow)

    @property
    def seniority(self) -> Optional[str]:
        from app.services.jobsources.seniority import parse_level

        level = parse_level(self.title)
        return level.key if level else None


class Thread(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source: MailSource = Field(index=True)
    subject: str
    counterpart: Optional[str] = None
    provider_thread_id: Optional[str] = Field(default=None, index=True)
    application_id: Optional[int] = Field(default=None, foreign_key="application.id", index=True)
    snippet: Optional[str] = None
    last_message_at: datetime = Field(default_factory=utcnow, index=True)
    created_at: datetime = Field(default_factory=utcnow)
    # Relevance scoring + human review loop. match_score is the classifier
    # score at ingest; needs_review marks borderline threads awaiting a
    # verdict; review_verdict records the label ("relevant"/"junk") — the
    # accumulated labels are the training set for tuning the rules.
    match_score: int = 0
    needs_review: bool = Field(default=False, index=True)
    review_verdict: Optional[str] = None
    # Why the user labeled it junk: "sender" | "topic" | "personal" |
    # "other" — structured training signal alongside the verdict.
    junk_reason: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    # Lane the thread belongs to: "outreach" (human-initiated contact),
    # "update" (automated notifications), "research" (paid studies —
    # quarantined from job mail). Computed at ingest by
    # rules.classify_mail_kind.
    mail_kind: str = Field(default="update", index=True)
    # Advisory sketch signals from rules.risk_flags — e.g.
    # ["payment_requested", "free_email_sender"]. Stored as JSON.
    risk_flags: Optional[list[str]] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Actionable-outreach attention computed at ingest/backfill. "high" means
    # the message has independent concrete-opportunity and response-request
    # signals; reasons make the heuristic inspectable in the UI/API.
    attention_level: str = Field(default="normal", index=True)
    attention_reasons: Optional[list[str]] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Set when the latest inbound message was successfully mirrored to Gmail's
    # STARRED label. Null also means "not yet attempted/eligible", not failure.
    gmail_starred_at: Optional[datetime] = None

    application: Optional[Application] = Relationship(back_populates="threads")
    messages: list["Message"] = Relationship(back_populates="thread")


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    thread_id: int = Field(foreign_key="thread.id", index=True)
    external_id: Optional[str] = Field(default=None, unique=True, index=True)
    direction: MessageDirection
    sender: str
    # Transport context retained so attention backfill applies the same
    # bulk/direct precision rules as ingest; raw headers are not stored.
    is_bulk: bool = Field(default=False)
    body_text: Optional[str] = None
    sent_at: datetime = Field(default_factory=utcnow)

    thread: Thread = Relationship(back_populates="messages")


class ThreadApplication(SQLModel, table=True):
    """Join table: a mail thread can cover several applications.

    ATS systems merge confirmations for different reqs under one
    subject/sender pair, so one provider thread routinely maps to more
    than one Application. ``Thread.application_id`` stays the primary
    (display/stage-signal) link; this table records every link.
    """

    thread_id: int = Field(foreign_key="thread.id", primary_key=True)
    application_id: int = Field(foreign_key="application.id", primary_key=True)


class SyncState(SQLModel, table=True):
    """Per-source sync cursor (e.g. Gmail historyId)."""

    source: str = Field(primary_key=True)
    cursor: Optional[str] = None
    updated_at: datetime = Field(default_factory=utcnow)


class TrackedOrg(SQLModel, table=True):
    """Organization whose people we always ingest mail from — staffing
    agencies, recruiters, universities — even when a message has no
    job-related keywords. `careers_url` optionally points at the org's own
    career site so the job-source poller can pull its openings."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    domain: str = Field(unique=True, index=True)
    # Extra sender domains (comma-separated) — agencies often mail from a
    # parent/career domain different from their site (myKelly recruits
    # from kellyservices.com). Counted as watched domains and used for
    # staffing-org sender matching.
    domain_aliases: Optional[str] = None
    careers_url: Optional[str] = None
    # Staffing agencies get threads auto-linked to a kind=staffing
    # Application (the Staffing tab pipeline) rather than a job app.
    is_staffing: bool = Field(default=False)
    # Consulting firms post defined reqs like employers, so mail routes
    # per-role — the flag is classification/display only, mutually
    # exclusive with is_staffing.
    is_consulting: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utcnow)


class UserProfile(SQLModel, table=True):
    """Single-user job-search targeting profile, keyed by the connected
    Gmail address. Drives future matching/scoring and documents intent."""

    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    target_locations: Optional[str] = None  # e.g. "DFW / North Texas"
    role_domains: Optional[str] = None  # e.g. "medical device, med informatics"
    excluded_keywords: Optional[str] = None  # comma-separated title blacklist
    company_size_pref: Optional[str] = None  # e.g. "small to medium"
    employment_types: Optional[str] = None  # e.g. "contract, part-time, full-time"
    notes: Optional[str] = None
    # Contact/identity fields — used by cover letters, resume headers, and
    # application forms later.
    full_name: Optional[str] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    portfolio_url: Optional[str] = None
    salary_expectation: Optional[str] = None
    work_authorization: Optional[str] = None
    # Master resume: raw file kept under DATA_DIR/resumes/, extracted text
    # here so the matcher/tailoring features can use it without re-parsing.
    resume_filename: Optional[str] = None
    resume_text: Optional[str] = None
    resume_uploaded_at: Optional[datetime] = None
    # UI-managed LLM provider chain (overrides LLM_PROVIDERS env when set).
    # Stored as JSON list of {name, base_url, api_key, model}.
    llm_providers: Optional[list] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Skills/credentials the user has explicitly confirmed they lack
    # ("PhD in Physics", "wet-lab experience"). Confirmed per-listing from
    # match reports; matched against JD requirements windows at scoring
    # time. JSON list of free-text phrases.
    missing_skills: Optional[list] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Qualifications the user HAS that don't belong on a resume — work
    # authorization details, citizenship, relocation/travel flexibility,
    # certifications kept off the page. Appended to the resume text seen
    # by the scorer and match analyst (never the resume writer).
    confirmed_skills: Optional[list] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Generation length targets injected into the writer prompts —
    # free-text directives like "2 pages" / "one page".
    resume_length_limit: Optional[str] = None
    cover_letter_length_limit: Optional[str] = None
    # Personal style rules pinned by the user from cover-letter revisions —
    # injected into all future cover-letter generations, reviews, and revisions.
    cover_letter_style_rules: Optional[list] = Field(
        default=None, sa_column=Column(JSON)
    )
    # Auto-extracted and user-managed links from the master resume (Linktree,
    # portfolio, GitHub, ORCID, publications) with fetched context summaries.
    resume_links: Optional[list] = Field(
        default=None, sa_column=Column(JSON)
    )
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def resume_fingerprint(self) -> Optional[str]:
        """Hash of the cleaned resume text analyses consume — exposed on
        ProfileRead so the UI can flag reports from an older resume."""
        from app.services.resume import resume_fingerprint

        return resume_fingerprint(self.resume_text) or None


# --- API schemas (no table) ---


class ApplicationCreate(SQLModel):
    company: str
    role: str
    source: JobSource = JobSource.OTHER
    stage: ApplicationStage = ApplicationStage.SAVED
    kind: ApplicationKind = ApplicationKind.JOB
    url: Optional[str] = None
    location: Optional[str] = None
    notes: Optional[str] = None


class ApplicationUpdate(SQLModel):
    company: Optional[str] = None
    role: Optional[str] = None
    source: Optional[JobSource] = None
    stage: Optional[ApplicationStage] = None
    kind: Optional[ApplicationKind] = None
    url: Optional[str] = None
    location: Optional[str] = None
    notes: Optional[str] = None


class ThreadRead(SQLModel):
    id: int
    source: MailSource
    subject: str
    counterpart: Optional[str]
    application_id: Optional[int]
    snippet: Optional[str]
    last_message_at: datetime
    match_score: int = 0
    needs_review: bool = False
    review_verdict: Optional[str] = None
    mail_kind: str = "update"
    risk_flags: Optional[list[str]] = None
    attention_level: str = "normal"
    attention_reasons: Optional[list[str]] = None
    gmail_starred_at: Optional[datetime] = None
    # Every application this thread is linked to (primary first). Populated
    # by the threads endpoints from ThreadApplication; defaults empty for
    # ORM-validated responses that don't set it.
    application_ids: list[int] = []
    provider_thread_id: Optional[str] = None


class MessageRead(SQLModel):
    id: int
    direction: MessageDirection
    sender: str
    body_text: Optional[str]
    sent_at: datetime


class ThreadUpdate(SQLModel):
    application_id: Optional[int] = None
    review_verdict: Optional[str] = None  # "relevant" | "junk"
    junk_reason: Optional[str] = None  # "sender" | "topic" | "personal" | "other"


class BlockedSender(SQLModel, table=True):
    """Sender the user marked as always-junk — domain or full address.
    Checked by the classifier before scoring; watched orgs still win."""

    id: Optional[int] = Field(default=None, primary_key=True)
    pattern: str = Field(unique=True, index=True)  # lowercase domain or email
    kind: str = "domain"  # "domain" | "email"
    created_at: datetime = Field(default_factory=utcnow)


class BlockedSenderCreate(SQLModel):
    pattern: str
    kind: Optional[str] = None  # auto-detected from "@" when omitted


class BlockedSenderRead(SQLModel):
    id: int
    pattern: str
    kind: str
    created_at: datetime


class TrackedOrgCreate(SQLModel):
    name: str
    domain: str
    domain_aliases: Optional[str] = None
    careers_url: Optional[str] = None
    is_staffing: bool = False
    is_consulting: bool = False


class TrackedOrgUpdate(SQLModel):
    name: Optional[str] = None
    domain: Optional[str] = None
    domain_aliases: Optional[str] = None
    careers_url: Optional[str] = None
    is_staffing: Optional[bool] = None
    is_consulting: Optional[bool] = None


class ResumeApplyIn(SQLModel):
    """User-approved tailored-resume changes (possibly hand-edited).

    Two lanes reviewed separately in the UI: `changes` are gap-targeted
    edits, `structural` are broader rewrites. Each entry needs at least
    `detail` — the literal text to insert or the rewrite instruction.
    """

    changes: list[dict] = []
    structural: list[dict] = []


class JobListingRead(SQLModel):
    id: int
    source: str
    external_id: Optional[str]
    title: str
    company: str
    url: str
    location: Optional[str]
    description: Optional[str]
    match_score: Optional[float]
    match_breakdown: Optional[dict]
    match_analysis: Optional[dict]
    tailored_resume: Optional[dict]
    cover_letter: Optional[dict]
    salary_min: Optional[float]
    salary_max: Optional[float]
    salary_text: Optional[str]
    seniority: Optional[str]
    status: ListingStatus
    tracked_org_id: Optional[int]
    # True when a DIFFERENT listing for the same job (same URL or same
    # company+title) is already in the pipeline — saving would duplicate
    # the application. Populated by the listings endpoints.
    already_in_pipeline: bool = False
    first_seen_at: datetime
    last_seen_at: datetime

    @field_validator("description", mode="after")
    @classmethod
    def _clean_description(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return value
        from app.services.jobsources.jobtext import clean_job_description

        return clean_job_description(value)


class ProfileRead(SQLModel):
    id: int
    email: str
    target_locations: Optional[str]
    role_domains: Optional[str]
    excluded_keywords: Optional[str]
    company_size_pref: Optional[str]
    employment_types: Optional[str]
    notes: Optional[str]
    full_name: Optional[str]
    phone: Optional[str]
    linkedin_url: Optional[str]
    portfolio_url: Optional[str]
    salary_expectation: Optional[str]
    work_authorization: Optional[str]
    resume_filename: Optional[str]
    resume_uploaded_at: Optional[datetime]
    resume_fingerprint: Optional[str]
    missing_skills: Optional[list[str]] = None
    confirmed_skills: Optional[list[str]] = None
    resume_length_limit: Optional[str] = None
    cover_letter_length_limit: Optional[str] = None
    cover_letter_style_rules: Optional[list[str]] = None
    resume_links: Optional[list[dict]] = None
    updated_at: datetime


class ProfileUpdate(SQLModel):
    email: Optional[str] = None
    target_locations: Optional[str] = None
    role_domains: Optional[str] = None
    excluded_keywords: Optional[str] = None
    company_size_pref: Optional[str] = None
    employment_types: Optional[str] = None
    notes: Optional[str] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    portfolio_url: Optional[str] = None
    salary_expectation: Optional[str] = None
    work_authorization: Optional[str] = None
    missing_skills: Optional[list[str]] = None
    confirmed_skills: Optional[list[str]] = None
    resume_length_limit: Optional[str] = None
    cover_letter_length_limit: Optional[str] = None
    resume_text: Optional[str] = None


class MissingSkillIn(SQLModel):
    """One user-confirmed missing skill/credential phrase."""

    phrase: str


class NormalizeIn(SQLModel):
    """Formatting findings to apply to the master .docx resume."""

    fix_ids: list[str]


class ResumeRead(SQLModel):
    filename: Optional[str]
    uploaded_at: Optional[datetime]
    text: Optional[str]


class LLMProviderEntry(SQLModel):
    name: str
    base_url: str
    api_key: str = ""
    model: str
    embedding_model: str = ""
    embedding_batch: bool = False


class LLMSettingsUpdate(SQLModel):
    # Empty list clears the override → fall back to env config.
    providers: list[LLMProviderEntry] = []


class LLMSettingsRead(SQLModel):
    source: str  # "custom" (DB) | "env"
    providers: list[dict]


class TrackedOrgRead(SQLModel):
    id: int
    name: str
    domain: str
    domain_aliases: Optional[str] = None
    careers_url: Optional[str] = None
    is_staffing: bool = False
    is_consulting: bool = False
    created_at: datetime


class MaterialKind(str, Enum):
    RESUME = "resume"
    COVER_LETTER = "cover_letter"


class MaterialOrigin(str, Enum):
    UPLOADED = "uploaded"
    GENERATED = "generated"
    IMPORTED = "imported"


class ApplicationMaterial(SQLModel, table=True):
    """One application artifact — a resume or cover letter the user wrote,
    uploaded, or the system generated.

    `text` holds the editable content (extracted from the uploaded file or
    produced by generation); role/company/notes give retrieval enough
    context to find "past BME cover letters" as style references for
    tailored documents. application_id/listing_id link it to the job it
    was written for, when known.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: MaterialKind = Field(index=True)
    filename: str
    text: str = ""
    origin: MaterialOrigin = Field(default=MaterialOrigin.UPLOADED)
    role: Optional[str] = None
    company: Optional[str] = None
    notes: Optional[str] = None
    application_id: Optional[int] = Field(
        default=None, foreign_key="application.id", index=True
    )
    listing_id: Optional[int] = Field(
        default=None, foreign_key="joblisting.id", index=True
    )
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class MaterialCreate(SQLModel):
    kind: MaterialKind = MaterialKind.RESUME
    filename: str = "untitled"
    text: str = ""
    origin: MaterialOrigin = MaterialOrigin.UPLOADED
    role: Optional[str] = None
    company: Optional[str] = None
    notes: Optional[str] = None
    application_id: Optional[int] = None
    listing_id: Optional[int] = None


class MaterialUpdate(SQLModel):
    kind: Optional[MaterialKind] = None
    filename: Optional[str] = None
    text: Optional[str] = None
    role: Optional[str] = None
    company: Optional[str] = None
    notes: Optional[str] = None
    application_id: Optional[int] = None
    listing_id: Optional[int] = None


class MaterialUploadResult(SQLModel):
    """Bulk-import outcome — per-file failures don't sink the batch."""

    materials: list["MaterialRead"]
    errors: list[str] = []


class MaterialRead(SQLModel):
    id: int
    kind: MaterialKind
    filename: str
    text: str
    origin: MaterialOrigin
    role: Optional[str]
    company: Optional[str]
    notes: Optional[str]
    application_id: Optional[int]
    listing_id: Optional[int]
    created_at: datetime
    updated_at: datetime


class ResumeMarkdownIn(SQLModel):
    """Hand-edited tailored-resume body — persisted back onto the listing."""

    markdown: str


class CoverLetterReviewIn(SQLModel):
    """Optional updated cover-letter draft submitted for AI critique."""

    markdown: Optional[str] = None


class CoverLetterReviseIn(SQLModel):
    """Guided AI revision request for the listing's cover letter draft."""

    instructions: str = ""
    use_review: bool = True
    markdown: Optional[str] = None


class CoverLetterRestoreIn(SQLModel):
    """Restore a specific snapshot from the listing's cover-letter history."""

    draft_id: str


class StyleRuleIn(SQLModel):
    """Standing cover-letter writing rule saved to UserProfile."""

    rule: str


class ResumeLinkAddIn(SQLModel):
    """Add a manual profile/portfolio/publication link for context enrichment."""

    url: str
    label: Optional[str] = None


class ResumeLinkUpdateIn(SQLModel):
    """Toggle or edit an extracted/saved resume link entry."""

    url: str
    enabled: Optional[bool] = None
    label: Optional[str] = None
    summary: Optional[str] = None


class ResumeLinkRefreshIn(SQLModel):
    """Refresh all enabled links (url=None) or a single link."""

    url: Optional[str] = None
    reset_summary: bool = False


class ListingUpdate(SQLModel):
    """Hand edits to a listing's identifying fields — scraped values are
    occasionally wrong or truncated (e.g. LinkedIn URLs missing the
    full path), so the user can correct them after the fact."""

    title: Optional[str] = None
    company: Optional[str] = None
    url: Optional[str] = None
    location: Optional[str] = None
