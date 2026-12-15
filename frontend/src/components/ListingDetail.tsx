import { useEffect, useState } from 'react'
import { api } from '../api'
import type { JobListing, MatchAnalysis, ResumeChange } from '../types'
import { resumeArtifactStale, useResumeFingerprint } from '../hooks/useResumeFingerprint'
import { AnalysisResults } from './MatchReport'
import { ExternalLinkIcon } from './badges'
import { ReportScoreStat } from './jobcard'

const POLL_MS = 4_000
const MAX_POLLS = 90 // ~6 min ceiling for slow local models

const STAGE_LABELS: Record<string, string> = {
  extracting: 'extracting requirements from the posting',
  matching: 'matching requirements against your resume',
  analyzing: 'checking match gaps',
  planning: 'proposing resume changes',
  writing: 'writing tailored resume',
}

const BREAKDOWN_LABELS: Record<string, string> = {
  domain: 'Role domains',
  semantic: 'Resume similarity',
  keywords: 'Keyword coverage',
}

interface ListingDetailProps {
  listing: JobListing
  onClose: () => void
  onChanged?: () => void
}

export function ListingDetail({ listing: initial, onClose, onChanged }: ListingDetailProps) {
  const [listing, setListing] = useState(initial)
  const [polls, setPolls] = useState(0)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState<'analyze' | 'resume' | 'apply' | 'save' | 'dismiss' | null>(null)
  // Review drafts: id → {checked, detail} — seeded when a plan arrives,
  // user can approve/decline/edit each proposed change Ancestry-style.
  const [drafts, setDrafts] = useState<Record<string, { checked: boolean; detail: string }>>({})
  const [now, setNow] = useState(() => Date.now())
  const [editingResume, setEditingResume] = useState(false)
  const [resumeDraft, setResumeDraft] = useState('')
  const [resumeSaving, setResumeSaving] = useState(false)
  const [materialSaving, setMaterialSaving] = useState(false)
  const [materialSaved, setMaterialSaved] = useState(false)
  // Formatted .docx export is only possible when the uploaded master
  // resume is itself a .docx (it donates the styles).
  const [docxAvailable, setDocxAvailable] = useState(false)

  const analysis = listing.match_analysis
  const tailored = listing.tailored_resume
  const analysisRunning = analysis?.status === 'running'
  const resumeRunning = tailored?.status === 'running'
  const plan = tailored?.status === 'review' ? tailored.plan : undefined
  const resumeFp = useResumeFingerprint()
  const analysisStale =
    analysis?.status === 'done' &&
    resumeArtifactStale(analysis.resume_fingerprint, resumeFp)
  const tailoredStale =
    (tailored?.status === 'review' || tailored?.status === 'done') &&
    resumeArtifactStale(tailored.resume_fingerprint, resumeFp)

  // Seed edit drafts when a new plan lands (keyed by generation time so
  // re-planning resets unchecked/edited state). Structural ids (s*) and
  // gap-change ids (c*) never collide.
  const [prevGeneratedAt, setPrevGeneratedAt] = useState<string | undefined>(undefined)
  if (tailored?.generated_at !== prevGeneratedAt) {
    setPrevGeneratedAt(tailored?.generated_at)
    if (plan) {
      setDrafts(
        Object.fromEntries(
          [...plan.changes, ...(plan.structural ?? [])].map((c) => [
            c.id,
            { checked: true, detail: c.detail },
          ]),
        ),
      )
    }
  }
  useEffect(() => {
    api
      .getResume()
      .then((r) =>
        setDocxAvailable(
          !!r?.filename?.toLowerCase().endsWith('.docx'),
        ),
      )
      .catch(() => setDocxAvailable(false))
  }, [])

  const anyRunning = analysisRunning || resumeRunning

  // Refetch while either LLM job runs; both settle into the same row.
  useEffect(() => {
    if (!anyRunning || polls >= MAX_POLLS) return
    const id = setInterval(async () => {
      setPolls((p) => p + 1)
      try {
        setListing(await api.getListing(listing.id))
      } catch {
        // transient poll failure — next tick retries
      }
    }, POLL_MS)
    return () => clearInterval(id)
  }, [anyRunning, polls, listing.id])

  useEffect(() => {
    if (!anyRunning) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [anyRunning])

  const runAnalysis = async (force: boolean) => {
    setBusy('analyze')
    setActionError(null)
    try {
      setListing(await api.analyzeListing(listing.id, force))
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'match report failed')
    } finally {
      setBusy(null)
    }
  }

  const runTailor = async (force: boolean) => {
    setBusy('resume')
    setActionError(null)
    try {
      setListing(await api.tailorListingResume(listing.id, force))
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'resume planning failed')
    } finally {
      setBusy(null)
    }
  }

  const applyChanges = async () => {
    if (!plan) return
    const all = [...plan.changes, ...(plan.structural ?? [])]
    const approved = all.filter((c) => drafts[c.id]?.checked)
    const changes = approved.filter((c) => !c.id.startsWith('s'))
    const structural = approved.filter((c) => c.id.startsWith('s'))
    if (approved.length === 0) {
      setActionError('Approve at least one change, or re-plan.')
      return
    }
    setBusy('apply')
    setActionError(null)
    try {
      setListing(
        await api.applyListingResume(
          listing.id,
          changes.map((c) => ({ ...c, detail: drafts[c.id]?.detail ?? c.detail })),
          structural.map((c) => ({ ...c, detail: drafts[c.id]?.detail ?? c.detail })),
        ),
      )
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'resume generation failed')
    } finally {
      setBusy(null)
    }
  }

  const saveResumeEdit = async () => {
    setResumeSaving(true)
    setActionError(null)
    try {
      setListing(await api.updateListingResume(listing.id, resumeDraft))
      setEditingResume(false)
      onChanged?.()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'resume save failed')
    } finally {
      setResumeSaving(false)
    }
  }

  const saveToMaterials = async () => {
    const markdown = tailored?.markdown
    if (!markdown) return
    setMaterialSaving(true)
    setActionError(null)
    setMaterialSaved(false)
    try {
      await api.createMaterial({
        kind: 'resume',
        filename: `${listing.company} - ${listing.title} (tailored).md`,
        text: markdown,
        origin: 'generated',
        role: listing.title,
        company: listing.company,
        listing_id: listing.id,
      })
      setMaterialSaved(true)
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'failed to save to materials')
    } finally {
      setMaterialSaving(false)
    }
  }

  const save = async () => {
    setBusy('save')
    setActionError(null)
    try {
      await api.saveListing(listing.id)
      onChanged?.()
      onClose()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'save failed')
      setBusy(null)
    }
  }

  const dismiss = async () => {
    setBusy('dismiss')
    setActionError(null)
    try {
      await api.dismissListing(listing.id)
      onChanged?.()
      onClose()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'dismiss failed')
      setBusy(null)
    }
  }

  const elapsed = (started?: string) =>
    started ? Math.max(0, Math.floor((now - new Date(started).getTime()) / 1000)) : null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90dvh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-neutral-800 bg-neutral-900 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-start justify-between gap-3 border-b border-neutral-800 px-5 py-4">
          <div className="min-w-0">
            <p className="truncate text-xs uppercase tracking-wide text-neutral-500">
              {listing.company} · {listing.source}
            </p>
            <h2 className="mt-0.5 text-lg font-semibold text-neutral-100">{listing.title}</h2>
            <p className="mt-1 text-sm text-neutral-400">
              {listing.location ?? 'Location unspecified'}
              {listing.seniority ? ` · ${listing.seniority}` : ''}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <a
              href={listing.url}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-neutral-700 px-2.5 py-1 text-xs text-neutral-300 hover:bg-neutral-800"
            >
              Open <ExternalLinkIcon className="ml-0.5 inline h-[1em] w-[1em] align-[-0.15em]" />
            </a>
            <button
              onClick={onClose}
              className="rounded-lg px-2 py-1 text-neutral-500 hover:bg-neutral-800 hover:text-neutral-200"
              aria-label="Close"
            >
              ✕
            </button>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          <ScoreSection listing={listing} />

          {listing.description && (
            <details className="mt-4 rounded-lg border border-neutral-800 bg-neutral-950">
              <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-neutral-300">
                Job description
              </summary>
              <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap px-3 pb-3 text-xs text-neutral-400">
                {listing.description}
              </pre>
            </details>
          )}

          <div className="mt-5 flex flex-wrap gap-2">
            <button
              onClick={() => void runAnalysis(analysis?.status === 'done')}
              disabled={busy !== null || analysisRunning}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
            >
              {analysisRunning
                ? `Report running… ${STAGE_LABELS[analysis?.stage ?? ''] ?? ''}`
                : analysis?.status === 'done'
                  ? 'Re-run match report'
                  : 'Run match report'}
            </button>
            <button
              onClick={() => void runTailor(true)}
              disabled={busy !== null || resumeRunning}
              className="rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium hover:bg-violet-500 disabled:opacity-50"
            >
              {resumeRunning
                ? `Working… ${STAGE_LABELS[tailored?.stage ?? ''] ?? ''}`
                : tailored?.status === 'done'
                  ? 'Re-plan resume'
                  : 'Plan tailored resume'}
            </button>
            {listing.status === 'new' && (
              <>
                <button
                  onClick={() => void save()}
                  disabled={busy !== null}
                  className="rounded-lg bg-emerald-700 px-3 py-1.5 text-sm font-medium hover:bg-emerald-600 disabled:opacity-50"
                >
                  {busy === 'save' ? 'Saving…' : 'Save to pipeline'}
                </button>
                <button
                  onClick={() => void dismiss()}
                  disabled={busy !== null}
                  className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
                >
                  {busy === 'dismiss' ? 'Dismissing…' : 'Dismiss'}
                </button>
              </>
            )}
          </div>
          {actionError && <p className="mt-2 text-sm text-red-400">{actionError}</p>}

          {(analysisRunning || analysis?.status === 'error') && (
            <section className="mt-6">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
                Match report
              </h3>
              {analysisRunning ? (
                <p className="text-sm text-neutral-400">
                  {STAGE_LABELS[analysis?.stage ?? ''] ?? 'working'}
                  {elapsed(analysis?.started_at) !== null &&
                    ` · ${elapsed(analysis?.started_at)}s elapsed`}
                </p>
              ) : (
                <p className="text-sm text-red-400">
                  Match report failed: {analysis?.error ?? 'unknown error'}
                </p>
              )}
            </section>
          )}

          {analysis?.status === 'done' && analysis.requirements && (
            <section className="mt-6">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
                Match report
              </h3>
              {analysisStale && (
                <p className="mb-2 text-xs text-amber-400">
                  Resume changed since this report — re-run it for the
                  current resume.
                </p>
              )}
              <AnalysisResults
                analysis={analysis as MatchAnalysis}
                requirements={analysis.requirements}
                resumeItems={analysis.resume_items ?? []}
                onMissingSkillSaved={onChanged}
              />
            </section>
          )}

          {(resumeRunning ||
            tailored?.status === 'error' ||
            tailored?.status === 'review' ||
            tailored?.status === 'done') && (
            <section className="mt-6">
              <div className="mb-2 flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                  Tailored resume
                </h3>
                {tailored?.status === 'done' && tailored.markdown && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    <button
                      onClick={() => downloadMarkdown(tailored.markdown ?? '')}
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                    >
                      Download .md
                    </button>
                    <a
                      href={api.listingResumePdfUrl(listing.id)}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                    >
                      View PDF
                    </a>
                    {docxAvailable ? (
                      <a
                        href={api.listingResumeDocxUrl(listing.id)}
                        className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                      >
                        Download .docx
                      </a>
                    ) : (
                      <span
                        className="cursor-not-allowed rounded border border-neutral-800 px-2 py-1 text-neutral-600"
                        title="Formatted .docx export requires a .docx master resume — upload one on the Profile page"
                      >
                        .docx needs .docx resume
                      </span>
                    )}
                    <button
                      onClick={() => {
                        setResumeDraft(tailored.markdown ?? '')
                        setEditingResume((v) => !v)
                      }}
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                    >
                      {editingResume ? 'Done editing' : 'Edit'}
                    </button>
                    <button
                      onClick={() => void saveToMaterials()}
                      disabled={materialSaving}
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
                    >
                      {materialSaving
                        ? 'Saving…'
                        : materialSaved
                          ? 'Saved to materials ✓'
                          : 'Save to materials'}
                    </button>
                  </div>
                )}
              </div>
              {tailoredStale && (
                <p className="mb-2 text-xs text-amber-400">
                  Resume changed since this was generated — re-plan for the
                  current resume.
                </p>
              )}
              {resumeRunning ? (
                <p className="text-sm text-neutral-400">
                  {STAGE_LABELS[tailored?.stage ?? ''] ?? 'working'}
                  {elapsed(tailored?.started_at) !== null &&
                    ` · ${elapsed(tailored?.started_at)}s elapsed`}
                </p>
              ) : tailored?.status === 'error' ? (
                <p className="text-sm text-red-400">
                  Resume generation failed: {tailored.error ?? 'unknown error'}
                </p>
              ) : tailored?.status === 'review' && plan ? (
                <ResumePlanReview
                  plan={plan}
                  drafts={drafts}
                  busy={busy === 'apply'}
                  onDraft={(id, patch) =>
                    setDrafts((d) => ({ ...d, [id]: { ...d[id], ...patch } }))
                  }
                  onApply={() => void applyChanges()}
                />
              ) : editingResume && tailored?.markdown ? (
                <div className="flex flex-col gap-2">
                  <textarea
                    value={resumeDraft}
                    onChange={(e) => setResumeDraft(e.target.value)}
                    rows={20}
                    className="w-full rounded-lg border border-neutral-800 bg-neutral-950 p-3 font-mono text-xs leading-relaxed text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
                  />
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => void saveResumeEdit()}
                      disabled={resumeSaving}
                      className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
                    >
                      {resumeSaving ? 'Saving…' : 'Save edits'}
                    </button>
                    <button
                      onClick={() => setEditingResume(false)}
                      className="rounded-lg px-3 py-1.5 text-sm text-neutral-400 hover:bg-neutral-800"
                    >
                      Cancel
                    </button>
                    <span className="text-xs text-neutral-500">
                      Edits save back to this listing — PDF and .md export
                      reflect them.
                    </span>
                  </div>
                </div>
              ) : (
                tailored?.markdown && (
                  <div className="rounded-lg border border-neutral-800 bg-neutral-950 p-4">
                    <MarkdownLite text={tailored.markdown} />
                  </div>
                )
              )}
            </section>
          )}
        </div>

        <footer className="flex items-center justify-between border-t border-neutral-800 px-5 py-3 text-xs text-neutral-500">
          <span>Last seen {new Date(listing.last_seen_at).toLocaleDateString()}</span>
          <button onClick={onClose} className="text-neutral-400 hover:text-neutral-200">
            Close
          </button>
        </footer>
      </div>
    </div>
  )
}

interface ResumePlanReviewProps {
  plan: NonNullable<import('../types').TailoredResume['plan']>
  drafts: Record<string, { checked: boolean; detail: string }>
  busy: boolean
  onDraft: (id: string, patch: { checked?: boolean; detail?: string }) => void
  onApply: () => void
}

/** Ancestry-style review: approve/decline/edit each proposed change
 *  before any of them touch the resume. Gap-targeted edits and broader
 *  structural suggestions render as separate lanes. */
function ResumePlanReview({ plan, drafts, busy, onDraft, onApply }: ResumePlanReviewProps) {
  const changes = plan.changes ?? []
  const structural = plan.structural ?? []
  const all = [...changes, ...structural]
  const approvedCount = all.filter((c) => drafts[c.id]?.checked).length
  if (all.length === 0) {
    return (
      <p className="rounded-lg border border-neutral-800 bg-neutral-950 p-3 text-sm text-neutral-400">
        {plan.notes ||
          `No gaps to address — your resume already covers all ${plan.gap_count ?? 0} flagged requirements.`}
      </p>
    )
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="text-xs text-neutral-500">
        {changes.length} gap-targeted change{changes.length === 1 ? '' : 's'}
        {structural.length > 0 &&
          ` · ${structural.length} structural suggestion${structural.length === 1 ? '' : 's'}`}{' '}
        across {plan.gap_count ?? 'the'} match gap{(plan.gap_count ?? 0) === 1 ? '' : 's'}.
        Uncheck to decline, edit the detail to adjust. Nothing is applied until you confirm.
      </p>
      {plan.notes && (
        <p className="rounded-lg bg-neutral-800/60 p-2.5 text-xs text-neutral-300">
          {plan.notes}
        </p>
      )}
      {changes.length > 0 && (
        <ChangeLane
          title="Gap-targeted changes"
          hint="Surgical edits aimed at the partial/missing requirements above."
          chipClass="bg-violet-950 text-violet-300"
          changes={changes}
          drafts={drafts}
          onDraft={onDraft}
        />
      )}
      {structural.length > 0 && (
        <ChangeLane
          title="Structural suggestions"
          hint="Broader rewrites — section moves, merges, cuts. Higher impact, review carefully."
          chipClass="bg-amber-950 text-amber-300"
          changes={structural}
          drafts={drafts}
          onDraft={onDraft}
        />
      )}
      <div className="flex items-center gap-3">
        <button
          onClick={onApply}
          disabled={busy || approvedCount === 0}
          className="rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium hover:bg-violet-500 disabled:opacity-50"
        >
          {busy ? 'Writing resume…' : `Apply ${approvedCount} change${approvedCount === 1 ? '' : 's'}`}
        </button>
        {approvedCount === 0 && (
          <span className="text-xs text-neutral-500">Approve at least one change to continue.</span>
        )}
      </div>
    </div>
  )
}

interface ChangeLaneProps {
  title: string
  hint: string
  chipClass: string
  changes: ResumeChange[]
  drafts: Record<string, { checked: boolean; detail: string }>
  onDraft: (id: string, patch: { checked?: boolean; detail?: string }) => void
}

function ChangeLane({ title, hint, chipClass, changes, drafts, onDraft }: ChangeLaneProps) {
  return (
    <div>
      <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-neutral-500">
        {title}
      </h4>
      <p className="mb-2 text-xs text-neutral-600">{hint}</p>
      <ul className="flex flex-col gap-2">
        {changes.map((change) => {
          const draft = drafts[change.id] ?? { checked: true, detail: change.detail }
          return (
            <li
              key={change.id}
              className={`rounded-lg border p-2.5 transition-colors ${
                draft.checked
                  ? 'border-neutral-700 bg-neutral-950'
                  : 'border-neutral-800 bg-neutral-950/50 opacity-60'
              }`}
            >
              <div className="flex items-start gap-2">
                <input
                  type="checkbox"
                  checked={draft.checked}
                  onChange={(e) => onDraft(change.id, { checked: e.target.checked })}
                  className="mt-1 accent-sky-500"
                  aria-label={`Include change: ${change.summary}`}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-2 py-0.5 text-xs ${chipClass}`}>
                      {change.action.replace(/_/g, ' ')}
                    </span>
                    {change.requirement && (
                      <span className="text-xs text-neutral-500">
                        gap: {change.requirement}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-sm text-neutral-200">{change.summary}</p>
                  <textarea
                    value={draft.detail}
                    onChange={(e) => onDraft(change.id, { detail: e.target.value })}
                    rows={Math.min(4, Math.max(1, Math.ceil(draft.detail.length / 90)))}
                    className="mt-1.5 w-full resize-y rounded-md border border-neutral-800 bg-neutral-900 px-2 py-1 text-xs text-neutral-300 outline-none focus:border-sky-600"
                    aria-label="Change detail"
                  />
                </div>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function ScoreSection({ listing }: { listing: JobListing }) {
  const breakdown = listing.match_breakdown
  const score = listing.match_score
  if (score == null && !breakdown) {
    return <p className="text-sm text-neutral-500">Not scored yet.</p>
  }
  return (
    <section className="rounded-lg border border-neutral-800 bg-neutral-950 p-4">
      <div className="flex items-baseline gap-3">
        <span className="text-3xl font-bold text-neutral-100">
          {score != null ? Math.round(score) : '—'}
        </span>
        <span
          className="text-sm text-neutral-500"
          title="Fast blended estimate — semantic + keywords + role domain, adjusted by fit flags. The report score is the match report's holistic judgment."
        >
          match score
        </span>
        {listing.match_analysis?.status === 'done' &&
          listing.match_analysis.fit_score != null && (
            <ReportScoreStat score={listing.match_analysis.fit_score} />
          )}
      </div>
      {breakdown && (
        <div className="mt-3 flex flex-col gap-2">
          {(['domain', 'semantic', 'keywords'] as const).map((key) => {
            const value = breakdown[key]
            if (value == null) return null
            const raw = breakdown.raw?.[key]
            return (
              <div key={key} className="flex items-center gap-3 text-xs">
                <span className="w-32 shrink-0 text-neutral-400">
                  {BREAKDOWN_LABELS[key]}
                </span>
                <div className="h-2 flex-1 overflow-hidden rounded-full bg-neutral-800">
                  <div
                    className="h-full rounded-full bg-sky-600"
                    style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
                  />
                </div>
                <span
                  className="w-20 shrink-0 text-right text-neutral-500"
                  title={raw != null ? `raw ${raw.toFixed(1)}` : undefined}
                >
                  {Math.round(value)}
                  {raw != null && <span className="text-neutral-600"> ({raw.toFixed(0)})</span>}
                </span>
              </div>
            )
          })}
          {breakdown.fit_flags && breakdown.fit_flags.length > 0 && (
            <div className="mt-3 flex flex-col gap-1 border-t border-neutral-800 pt-2">
              {breakdown.fit_flags.map((flag, i) => (
                <p
                  key={i}
                  className={
                    flag.tone === 'good'
                      ? 'text-xs text-emerald-300/90'
                      : 'text-xs text-amber-300/90'
                  }
                >
                  {flag.tone === 'good' ? '✓' : '⚠'} {flag.label}
                </p>
              ))}
              {breakdown.fit_adjustment != null && breakdown.fit_adjustment !== 0 && (
                <p className="text-xs text-neutral-500">
                  score adjustment{' '}
                  {breakdown.fit_adjustment > 0 ? '+' : ''}
                  {breakdown.fit_adjustment}
                  {breakdown.uncapped_score != null &&
                    ` · unadjusted ${Math.round(breakdown.uncapped_score)}`}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  )
}

/** Minimal Markdown renderer — headings, bullets, bold. The tailored
 *  resume prompt constrains output to this subset. */
function MarkdownLite({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <div className="flex flex-col gap-1 text-sm text-neutral-300">
      {lines.map((line, i) => {
        const key = i
        const heading = /^(#{1,3})\s+(.*)$/.exec(line)
        if (heading) {
          const size = heading[1].length === 1 ? 'text-base' : 'text-sm'
          return (
            <p key={key} className={`${size} font-semibold text-neutral-100`}>
              <InlineMd text={heading[2]} />
            </p>
          )
        }
        const bullet = /^\s*[-*•]\s+(.*)$/.exec(line)
        if (bullet) {
          return (
            <p key={key} className="pl-4">
              <span className="text-neutral-500">•</span> <InlineMd text={bullet[1]} />
            </p>
          )
        }
        if (/^\s*\d+[.)]\s+/.test(line)) {
          return (
            <p key={key} className="pl-4">
              <InlineMd text={line.trim()} />
            </p>
          )
        }
        if (line.trim() === '') return <div key={key} className="h-1" />
        return (
          <p key={key}>
            <InlineMd text={line} />
          </p>
        )
      })}
    </div>
  )
}

function InlineMd({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g)
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith('**') && part.endsWith('**') ? (
          <strong key={i} className="font-semibold text-neutral-100">
            {part.slice(2, -2)}
          </strong>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  )
}

function downloadMarkdown(markdown: string) {
  const blob = new Blob([markdown], { type: 'text/markdown' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'tailored-resume.md'
  a.click()
  URL.revokeObjectURL(url)
}
