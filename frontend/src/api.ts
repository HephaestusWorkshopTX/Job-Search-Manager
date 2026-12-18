import type {
  Application,
  ApplicationKind,
  BlockedSender,
  ApplicationMaterial,
  MaterialUploadResult,
  ApplicationStage,
  FormatFinding,
  GmailCredentialsSummary,
  JobListing,
  JunkReason,
  LLMSettings,
  ListingStatus,
  MailSource,
  MaterialKind,
  Message,
  ResumeChange,
  ResumeInfo,
  SchedulerSettings,
  Thread,
  TrackedOrg,
  UserProfile,
} from './types'

const BASE = '/api'

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(`Request failed (${response.status}): ${detail}`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export interface ApplicationInput {
  company: string
  role: string
  source?: string
  stage?: ApplicationStage
  kind?: ApplicationKind
  url?: string | null
  location?: string | null
  notes?: string | null
}

export const api = {
  listApplications: (stage?: ApplicationStage, q?: string) => {
    const params = new URLSearchParams()
    if (stage) params.set('stage', stage)
    if (q) params.set('q', q)
    const suffix = params.size ? `?${params}` : ''
    return request<Application[]>(`/applications${suffix}`)
  },
  createApplication: (input: ApplicationInput) =>
    request<Application>('/applications', { method: 'POST', body: JSON.stringify(input) }),
  updateApplication: (id: number, patch: Partial<ApplicationInput>) =>
    request<Application>(`/applications/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  deleteApplication: (id: number) =>
    request<void>(`/applications/${id}`, { method: 'DELETE' }),
  getApplication: (id: number) => request<Application>(`/applications/${id}`),
  analyzeApplication: (id: number, force = false) =>
    request<Application>(`/applications/${id}/analyze${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  applicationListing: (id: number) =>
    request<JobListing>(`/applications/${id}/listing`),

  listThreads: (opts?: {
    source?: MailSource
    unlinkedOnly?: boolean
    review?: 'pending'
  }) => {
    const params = new URLSearchParams()
    if (opts?.source) params.set('source', opts.source)
    if (opts?.unlinkedOnly) params.set('unlinked_only', 'true')
    if (opts?.review) params.set('review', opts.review)
    const suffix = params.size ? `?${params}` : ''
    return request<Thread[]>(`/threads${suffix}`)
  },
  listMessages: (threadId: number) => request<Message[]>(`/threads/${threadId}/messages`),
  updateThread: (
    threadId: number,
    patch: {
      application_id?: number | null
      review_verdict?: 'relevant' | 'junk' | null
      junk_reason?: JunkReason | null
    },
  ) => request<Thread>(`/threads/${threadId}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  listBlockedSenders: () => request<BlockedSender[]>('/blocked-senders'),
  createBlockedSender: (pattern: string) =>
    request<BlockedSender>('/blocked-senders', { method: 'POST', body: JSON.stringify({ pattern }) }),
  deleteBlockedSender: (id: number) =>
    request<void>(`/blocked-senders/${id}`, { method: 'DELETE' }),

  gmailStatus: () =>
    request<{ configured: boolean; connected: boolean; email: string | null; last_sync_at: string | null }>(
      '/gmail/status',
    ),
  gmailAuthUrl: () => request<{ url: string }>('/gmail/auth-url'),
  gmailDisconnect: () => request<{ connected: boolean }>('/gmail/disconnect', { method: 'POST' }),
  getGmailCredentials: () => request<GmailCredentialsSummary>('/gmail/credentials'),
  saveGmailCredentials: (input: { client_id: string; client_secret: string; redirect_uri: string }) =>
    request<GmailCredentialsSummary>('/gmail/credentials', {
      method: 'PUT',
      body: JSON.stringify(input),
    }),
  gmailSyncNow: () =>
    request<{
      threads_new: number
      threads_updated: number
      messages_new: number
      skipped_unrelated: number
      linked: number
      errors: string[]
    }>('/gmail/sync', { method: 'POST' }),

  listTrackedOrgs: () => request<TrackedOrg[]>('/tracked-orgs'),
  createTrackedOrg: (input: {
    name: string
    domain: string
    domain_aliases?: string | null
    careers_url?: string | null
    is_staffing?: boolean
    is_consulting?: boolean
  }) =>
    request<TrackedOrg>('/tracked-orgs', { method: 'POST', body: JSON.stringify(input) }),
  updateTrackedOrg: (id: number, patch: {
    name?: string
    domain?: string
    domain_aliases?: string | null
    careers_url?: string | null
    is_staffing?: boolean
    is_consulting?: boolean
  }) =>
    request<TrackedOrg>(`/tracked-orgs/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  deleteTrackedOrg: (id: number) =>
    request<void>(`/tracked-orgs/${id}`, { method: 'DELETE' }),
  discoverOrgCareers: (id: number) =>
    request<{ careers_url: string | null; platform: string | null; adapter: string | null; pages_checked: number }>(
      `/tracked-orgs/${id}/discover-careers`,
      { method: 'POST' },
    ),

  listListings: (opts?: { status?: ListingStatus; source?: string; q?: string }) => {
    const params = new URLSearchParams()
    if (opts?.status) params.set('status', opts.status)
    if (opts?.source) params.set('source', opts.source)
    if (opts?.q) params.set('q', opts.q)
    const suffix = params.size ? `?${params}` : ''
    return request<JobListing[]>(`/listings${suffix}`)
  },
  pollListings: () =>
    request<{ orgs: number; fetched: number; new: number; updated: number; errors: string[] }>(
      '/listings/poll',
      { method: 'POST' },
    ),
  scoreListings: (force = false) =>
    request<{
      scored: number
      total: number
      stale?: number
      method?: string
      applications_linked?: number
    }>(`/listings/score${force ? '?force=true' : ''}`, { method: 'POST' }),
  enrichListings: () => request<{ started: boolean }>('/listings/enrich', { method: 'POST' }),
  enrichStatus: () =>
    request<{ running: boolean; done: number; total: number; errors: number }>('/listings/enrich/status'),
  getListing: (id: number) => request<JobListing>(`/listings/${id}`),
  updateListing: (
    id: number,
    patch: Partial<Pick<JobListing, 'title' | 'company' | 'url' | 'location'>>,
  ) =>
    request<JobListing>(`/listings/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  analyzeListing: (id: number, force = false) =>
    request<JobListing>(`/listings/${id}/analyze${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  tailorListingResume: (id: number, force = false) =>
    request<JobListing>(`/listings/${id}/resume${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  applyListingResume: (id: number, changes: ResumeChange[], structural: ResumeChange[] = []) =>
    request<JobListing>(`/listings/${id}/resume/apply`, {
      method: 'POST',
      body: JSON.stringify({ changes, structural }),
    }),
  listingResumePdfUrl: (id: number) => `/api/listings/${id}/resume.pdf`,
  listingResumeDocxUrl: (id: number) => `/api/listings/${id}/resume.docx`,
  listingCoverLetterPdfUrl: (id: number) => `/api/listings/${id}/cover-letter.pdf`,
  listingCoverLetterDocxUrl: (id: number) => `/api/listings/${id}/cover-letter.docx`,
  updateListingResume: (id: number, markdown: string) =>
    request<JobListing>(`/listings/${id}/resume`, {
      method: 'PUT',
      body: JSON.stringify({ markdown }),
    }),
  generateCoverLetter: (id: number, force = false) =>
    request<JobListing>(`/listings/${id}/cover-letter${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  updateListingCoverLetter: (id: number, markdown: string) =>
    request<JobListing>(`/listings/${id}/cover-letter`, {
      method: 'PUT',
      body: JSON.stringify({ markdown }),
    }),
  reviewCoverLetter: (id: number, markdown?: string, force = false) =>
    request<JobListing>(`/listings/${id}/cover-letter/review${force ? '?force=true' : ''}`, {
      method: 'POST',
      body: JSON.stringify(markdown !== undefined ? { markdown } : {}),
    }),
  reviseCoverLetter: (
    id: number,
    opts: { instructions?: string; use_review?: boolean; markdown?: string },
    force = false,
  ) =>
    request<JobListing>(`/listings/${id}/cover-letter/revise${force ? '?force=true' : ''}`, {
      method: 'POST',
      body: JSON.stringify({
        instructions: opts.instructions ?? '',
        use_review: opts.use_review ?? true,
        ...(opts.markdown !== undefined ? { markdown: opts.markdown } : {}),
      }),
    }),
  restoreCoverLetterDraft: (id: number, draftId: string) =>
    request<JobListing>(`/listings/${id}/cover-letter/restore`, {
      method: 'POST',
      body: JSON.stringify({ draft_id: draftId }),
    }),
  saveListing: (id: number) =>
    request<Application>(`/listings/${id}/save`, { method: 'POST' }),
  dismissListing: (id: number) =>
    request<JobListing>(`/listings/${id}/dismiss`, { method: 'POST' }),
  restoreListing: (id: number) =>
    request<JobListing>(`/listings/${id}/restore`, { method: 'POST' }),
  unsaveListing: (id: number) =>
    request<JobListing>(`/listings/${id}/unsave`, { method: 'POST' }),

  getProfile: () => request<UserProfile | null>('/profile'),
  saveProfile: (input: Partial<Omit<UserProfile, 'id' | 'updated_at'>>) =>
    request<UserProfile>('/profile', { method: 'PUT', body: JSON.stringify(input) }),
  extractProfileLinks: (force = false) =>
    request<UserProfile>(`/profile/links/extract${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
  refreshProfileLinks: (url?: string, resetSummary = false) =>
    request<UserProfile>('/profile/links/refresh', {
      method: 'POST',
      body: JSON.stringify({
        ...(url ? { url } : {}),
        reset_summary: resetSummary,
      }),
    }),
  addProfileLink: (url: string, label?: string) =>
    request<UserProfile>('/profile/links', {
      method: 'POST',
      body: JSON.stringify({ url, ...(label ? { label } : {}) }),
    }),
  updateProfileLink: (patch: {
    url: string
    enabled?: boolean
    label?: string
    summary?: string
  }) =>
    request<UserProfile>('/profile/links', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteProfileLink: (url: string) =>
    request<UserProfile>(`/profile/links?url=${encodeURIComponent(url)}`, {
      method: 'DELETE',
    }),
  uploadResume: async (file: File): Promise<UserProfile> => {
    const form = new FormData()
    form.append('file', file)
    const response = await fetch(`${BASE}/profile/resume`, { method: 'POST', body: form })
    if (!response.ok) {
      throw new Error(`Request failed (${response.status}): ${await response.text()}`)
    }
    return response.json() as Promise<UserProfile>
  },
  getResume: () => request<ResumeInfo>('/profile/resume'),
  deleteResume: () =>
    request<UserProfile>('/profile/resume', { method: 'DELETE' }),
  resumeDownloadUrl: () => '/api/profile/resume/download',
  resumeBackupUrl: () => '/api/profile/resume/backup/download',
  restoreResumeBackup: () =>
    request<UserProfile>('/profile/resume/restore', { method: 'POST' }),
  resumePreviewUrl: () => '/api/profile/resume/preview.docx',
  resumeLetterPreviewUrl: () => '/api/profile/resume/letter-preview.docx',
  resumeFormatReport: () =>
    request<{ is_docx: boolean; findings: FormatFinding[] }>(
      '/profile/resume/format-report',
    ),
  normalizeResume: (fix_ids: string[]) =>
    request<{ applied: number; findings: FormatFinding[] }>(
      '/profile/resume/normalize',
      { method: 'POST', body: JSON.stringify({ fix_ids }) },
    ),
  resumeMarkdown: () =>
    request<{ markdown: string }>('/profile/resume/markdown'),
  regenerateResume: (markdown: string) =>
    request<UserProfile>('/profile/resume/regenerate', {
      method: 'POST',
      body: JSON.stringify({ markdown }),
    }),

  listMaterials: (opts?: { kind?: MaterialKind; q?: string }) => {
    const params = new URLSearchParams()
    if (opts?.kind) params.set('kind', opts.kind)
    if (opts?.q) params.set('q', opts.q)
    const suffix = params.size ? `?${params}` : ''
    return request<ApplicationMaterial[]>(`/materials${suffix}`)
  },
  createMaterial: (input: Partial<ApplicationMaterial> & { kind: MaterialKind; filename: string }) =>
    request<ApplicationMaterial>('/materials', {
      method: 'POST',
      body: JSON.stringify(input),
    }),
  uploadMaterials: async (files: File[], kind: MaterialKind | 'auto'): Promise<MaterialUploadResult> => {
    const form = new FormData()
    for (const file of files) form.append('files', file)
    form.append('kind', kind)
    const response = await fetch(`${BASE}/materials/upload`, { method: 'POST', body: form })
    if (!response.ok) {
      throw new Error(`Request failed (${response.status}): ${await response.text()}`)
    }
    return response.json() as Promise<MaterialUploadResult>
  },
  updateMaterial: (id: number, patch: Partial<ApplicationMaterial>) =>
    request<ApplicationMaterial>(`/materials/${id}`, {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),
  deleteMaterial: (id: number) =>
    request<void>(`/materials/${id}`, { method: 'DELETE' }),
  addMissingSkill: (phrase: string) =>
    request<{ missing_skills: string[] }>('/profile/missing-skills', {
      method: 'POST',
      body: JSON.stringify({ phrase }),
    }),
  removeMissingSkill: (phrase: string) =>
    request<{ missing_skills: string[] }>('/profile/missing-skills', {
      method: 'DELETE',
      body: JSON.stringify({ phrase }),
    }),
  addConfirmedSkill: (phrase: string) =>
    request<{ confirmed_skills: string[] }>('/profile/confirmed-skills', {
      method: 'POST',
      body: JSON.stringify({ phrase }),
    }),
  removeConfirmedSkill: (phrase: string) =>
    request<{ confirmed_skills: string[] }>('/profile/confirmed-skills', {
      method: 'DELETE',
      body: JSON.stringify({ phrase }),
    }),
  addCoverLetterRule: (rule: string) =>
    request<{ cover_letter_style_rules: string[] }>('/profile/cover-letter-rules', {
      method: 'POST',
      body: JSON.stringify({ rule }),
    }),
  removeCoverLetterRule: (rule: string) =>
    request<{ cover_letter_style_rules: string[] }>('/profile/cover-letter-rules', {
      method: 'DELETE',
      body: JSON.stringify({ rule }),
    }),
  getLlmSettings: () => request<LLMSettings>('/profile/llm'),
  saveLlmSettings: (providers: {
    name: string
    base_url: string
    api_key: string
    model: string
    embedding_model?: string
    embedding_batch?: boolean
  }[]) =>
    request<LLMSettings>('/profile/llm', { method: 'PUT', body: JSON.stringify({ providers }) }),
  getSchedulerSettings: () => request<SchedulerSettings>('/settings/scheduler'),
  saveSchedulerSettings: (patch: Partial<Omit<SchedulerSettings, 'source'>>) =>
    request<SchedulerSettings>('/settings/scheduler', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),
  resetSchedulerSettings: () =>
    request<SchedulerSettings>('/settings/scheduler', { method: 'DELETE' }),
}
