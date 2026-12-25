export type ApplicationStage =
  | 'saved'
  | 'applied'
  | 'active'
  | 'screen'
  | 'interview'
  | 'offer'
  | 'rejected'
  | 'withdrawn'

export type JobSource = 'indeed' | 'linkedin' | 'direct' | 'other'
export type ApplicationKind = 'job' | 'staffing'
export type MailSource = 'gmail' | 'indeed-alert' | 'linkedin-alert' | 'ats' | 'other'
export type MessageDirection = 'inbound' | 'outbound'

export type MatchVerdict = 'matched' | 'partial' | 'missing'

export interface MatchRequirement {
  text: string
  kind: string
  category: string
  verdict: MatchVerdict
  evidence: string
}

export interface ResumeItem {
  text: string
  verdict: 'used' | 'partial' | 'unused'
}

export interface MatchAnalysis {
  status: 'running' | 'done' | 'error'
  /** Which LLM pass is running — 'extracting' | 'matching'. */
  stage?: string
  started_at?: string
  analyzed_at?: string
  error?: string
  requirements?: MatchRequirement[]
  resume_items?: ResumeItem[]
  /** Deterministic 0-100 rollup of requirement verdicts (report score). */
  fit_score?: number | null
  /** The LLM's own holistic estimate — stored for comparison only. */
  llm_fit_score?: number | null
  summary?: string
  description_source?: string
  /** Hash of the cleaned resume text this report consumed — compared
   *  against the profile fingerprint to flag pre-upload reports. */
  resume_fingerprint?: string | null
}

export interface Application {
  id: number
  company: string
  role: string
  source: JobSource
  stage: ApplicationStage
  kind: ApplicationKind
  url: string | null
  location: string | null
  notes: string | null
  match_analysis: MatchAnalysis | null
  /** Blended resume-match score mirrored from the linked listing. */
  match_score: number | null
  created_at: string
  updated_at: string
}

export type JunkReason = 'sender' | 'topic' | 'personal' | 'other'

export type MailKind = 'outreach' | 'update' | 'research'

export type RiskFlag =
  | 'payment_requested'
  | 'sensitive_info_requested'
  | 'urgency_pressure'
  | 'free_email_sender'

export type AttentionLevel = 'normal' | 'high'

export type AttentionReason =
  | 'recruiter_identity'
  | 'personalized_outreach'
  | 'concrete_role_details'
  | 'response_requested'

export interface Thread {
  id: number
  source: MailSource
  mail_kind: MailKind
  risk_flags: RiskFlag[] | null
  subject: string
  counterpart: string | null
  application_id: number | null
  application_ids: number[]
  snippet: string | null
  last_message_at: string
  match_score: number
  needs_review: boolean
  attention_level: AttentionLevel
  attention_reasons: AttentionReason[] | null
  gmail_starred_at: string | null
  review_verdict: 'relevant' | 'junk' | null
  junk_reason: JunkReason | null
  provider_thread_id: string | null
}

export interface GmailStatus {
  configured: boolean
  connected: boolean
  email: string | null
  last_sync_at: string | null
  /** Whether the stored OAuth grant can add Gmail stars/labels. */
  can_star: boolean
}

export interface BlockedSender {
  id: number
  pattern: string
  kind: 'domain' | 'email'
  created_at: string
}

export interface Message {
  id: number
  direction: MessageDirection
  sender: string
  body_text: string | null
  sent_at: string
}

export interface TrackedOrg {
  id: number
  name: string
  domain: string
  domain_aliases: string | null
  careers_url: string | null
  is_staffing: boolean
  is_consulting: boolean
  created_at: string
}

export type ListingStatus = 'new' | 'saved' | 'dismissed' | 'applied' | 'filtered'

export interface UserProfile {
  id: number
  email: string
  target_locations: string | null
  role_domains: string | null
  excluded_keywords: string | null
  company_size_pref: string | null
  employment_types: string | null
  notes: string | null
  full_name: string | null
  phone: string | null
  linkedin_url: string | null
  portfolio_url: string | null
  salary_expectation: string | null
  work_authorization: string | null
  resume_filename: string | null
  resume_uploaded_at: string | null
  /** Hash of the cleaned resume text analyses consume. */
  resume_fingerprint: string | null
  /** Skills/credentials confirmed missing — flagged on matching JDs. */
  missing_skills?: string[] | null
  /** Qualifications held but not resume-worthy — satisfy JD requirements. */
  confirmed_skills?: string[] | null
  /** Length targets injected into the resume/cover-letter writer prompts. */
  resume_length_limit?: string | null
  cover_letter_length_limit?: string | null
  cover_letter_style_rules?: string[] | null
  resume_links?: ResumeLink[] | null
  updated_at: string
}

export interface ResumeSublink {
  url: string
  label: string
  title?: string | null
  snippet?: string | null
  status: 'done' | 'skipped' | 'error' | 'pending'
}

export interface ResumeLink {
  url: string
  label: string
  source?: 'resume' | 'manual' | 'profile' | string
  enabled: boolean
  status: 'pending' | 'fetching' | 'done' | 'skipped' | 'error'
  title?: string | null
  summary?: string | null
  sublinks?: ResumeSublink[] | null
  fetched_at?: string | null
  error?: string | null
  note?: string | null
  user_edited?: boolean
}

export interface ResumeInfo {
  filename: string | null
  uploaded_at: string | null
  text: string | null
}

export interface FormatFinding {
  id: string
  role: string
  title: string
  detail: string
  suggestion: string
  fix: {
    type: string
    style?: string
    paragraphs: number[]
  }
}

export interface LLMProviderSetting {
  name: string
  base_url: string
  model: string
  /** Embeddings model override; empty = provider default. */
  embedding_model: string
  /** Opt-in: native batch embeddings endpoint (Gemini paid tiers). */
  embedding_batch: boolean
  /** Masked display value; submit it back unchanged to keep the stored key. */
  api_key: string
  key_set: boolean
}

export interface LLMSettings {
  source: 'custom' | 'env'
  providers: LLMProviderSetting[]
}

/** A visible stretch signal behind the match score — never a filter.
 * `code` is stable (degree-gap, degree-borderline, missing-skill,
 * domain-mismatch); `label` is human-readable. */
export interface FitFlag {
  code: string
  label: string
  /** Explicit score delta; defaults to the standard flag penalty. */
  delta?: number
  /** 'good' marks positive signals (e.g. similar to applied jobs). */
  tone?: 'warn' | 'good'
}

/** Per-component breakdown behind a listing's blended match_score.
 * Component values are range-normalized 0-100; `raw` holds the
 * unnormalized measurements. */
export interface ScoreBreakdown {
  semantic?: number | null
  keywords?: number | null
  domain?: number | null
  raw?: { semantic?: number | null; keywords?: number | null; domain?: number | null }
  score?: number
  weights?: Record<string, number>
  /** Stretch signals applied as bounded penalties — nothing removed. */
  fit_flags?: FitFlag[]
  /** Net score adjustment from flags/bonus (negative = penalized). */
  fit_adjustment?: number | null
  /** Blend score before flag adjustment. */
  uncapped_score?: number | null
}

/** One proposed resume change in a tailoring plan — user can approve,
 *  decline, or edit `detail` before applying. */
export interface ResumeChange {
  id: string
  requirement: string
  action: string
  summary: string
  detail: string
}

export interface CoverLetterSuggestion {
  target: string
  issue: string
  suggestion: string
}

export interface CoverLetterReview {
  status: 'running' | 'done' | 'error'
  started_at?: string
  analyzed_at?: string
  draft_hash?: string
  error?: string
  overall_score?: number
  summary?: string
  voice_match?: string
  length_assessment?: string
  strengths?: string[]
  covered_priorities?: string[]
  missed_priorities?: string[]
  cliches_or_flags?: string[]
  suggestions?: CoverLetterSuggestion[]
  references?: string[]
}

export interface CoverLetterRevisionState {
  status: 'running' | 'done' | 'error'
  started_at?: string
  finished_at?: string
  instructions?: string
  error?: string
}

export interface CoverLetterDraftSnapshot {
  id: string
  markdown: string
  source: 'generated' | 'edited' | 'revised' | 'restored' | string
  notes?: string
  score?: number | null
  word_count?: number
  created_at: string
}

export interface CoverLetter {
  status: 'running' | 'done' | 'error'
  /** Which step is running — 'studying_voice' or 'writing'. */
  stage?: string
  started_at?: string
  generated_at?: string
  edited_at?: string
  revised_at?: string
  error?: string
  markdown?: string
  /** Snapshot immediately before the last AI revision (powers Diff + Revert). */
  previous_markdown?: string
  /** Up to the 3 most recent previous drafts on this listing (newest first). */
  history?: CoverLetterDraftSnapshot[]
  /** Distilled voice notes extracted from the user's reference cover letters. */
  voice_profile?: string | null
  /** True when the listing's Skill Match Report informed this draft. */
  used_match_report?: boolean
  draft_hash?: string
  revision_notes?: string
  /** Filenames of uploaded reference cover letters used as voice samples. */
  references?: string[]
  word_count?: number
  /** Hash of the resume the letter was written against — staleness signal. */
  resume_fingerprint?: string | null
  review?: CoverLetterReview
  revising?: CoverLetterRevisionState
}

export interface IntegrityMissingItem {
  scope: 'header' | 'entry'
  entry: string
  field: string
  expected: string
}

export interface ResumeIntegrity {
  ok: boolean
  source_entries: number
  matched_entries: number
  missing_count: number
  missing: IntegrityMissingItem[]
}

export interface TailoredResume {
  status: 'running' | 'review' | 'done' | 'error'
  /** Which step is running — 'analyzing' | 'planning' | 'writing'. */
  stage?: string
  started_at?: string
  generated_at?: string
  error?: string
  markdown?: string
  page_count?: number
  integrity?: ResumeIntegrity
  plan?: {
    changes: ResumeChange[]
    /** Broader rewrites (restructure/merge/cut) — reviewed separately. */
    structural?: ResumeChange[]
    notes?: string
    gap_count?: number
  }
  applied_changes?: ResumeChange[]
  /** Hash of the resume the tailoring ran against — staleness signal. */
  resume_fingerprint?: string | null
}

export interface JobListing {
  id: number
  source: string
  external_id: string | null
  title: string
  company: string
  url: string
  location: string | null
  description: string | null
  match_score: number | null
  match_breakdown: ScoreBreakdown | null
  /** LLM requirements-vs-resume analysis (ancestry-style detail view). */
  match_analysis: MatchAnalysis | null
  /** LLM-generated tailored resume in Markdown. */
  tailored_resume: TailoredResume | null
  /** LLM-generated cover letter in plain text/Markdown. */
  cover_letter: CoverLetter | null
  salary_min: number | null
  salary_max: number | null
  salary_text: string | null
  seniority: string | null
  status: ListingStatus
  tracked_org_id: number | null
  /** Same job already tracked via a different listing — save is blocked. */
  already_in_pipeline: boolean
  first_seen_at: string
  last_seen_at: string
}

export type MaterialKind = 'resume' | 'cover_letter'
export type MaterialOrigin = 'uploaded' | 'generated' | 'imported'

export interface ApplicationMaterial {
  id: number
  kind: MaterialKind
  filename: string
  text: string
  origin: MaterialOrigin
  role: string | null
  company: string | null
  notes: string | null
  application_id: number | null
  listing_id: number | null
  created_at: string
  updated_at: string
}

export interface GmailCredentialsSummary {
  source: 'custom' | 'env'
  client_id: string
  secret_set: boolean
  redirect_uri: string
}

export interface SchedulerSettings {
  source: 'custom' | 'env'
  gmail_sync_enabled: boolean
  gmail_sync_interval_minutes: number
  job_sources_enabled: boolean
  job_sources_interval_hours: number
}

export interface MaterialUploadResult {
  materials: ApplicationMaterial[]
  /** Per-file import failures — "filename: reason". */
  errors: string[]
}
