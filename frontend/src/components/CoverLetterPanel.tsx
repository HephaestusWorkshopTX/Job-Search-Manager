import { useEffect, useState, type ReactNode } from 'react'
import { api } from '../api'
import type { JobListing } from '../types'
import { CoverLetterDisclaimers } from './CoverLetterDisclaimers'
import { CoverLetterHistoryBar } from './CoverLetterHistoryBar'
import { CoverLetterReviewCard } from './CoverLetterReviewCard'
import { CoverLetterStyleRules } from './CoverLetterStyleRules'
import { ResumeDiff } from './ResumeDiff'

interface CoverLetterPanelProps {
  listing: JobListing
  docxAvailable: boolean
  coverStale: boolean
  busy: boolean
  elapsed: (iso?: string) => number | null
  renderMarkdown: (text: string) => ReactNode
  onListingUpdated: (updated: JobListing) => void
  onError: (message: string | null) => void
  onChanged?: () => void
}

type LetterView = 'preview' | 'raw'

const COVER_STAGES: Record<string, string> = {
  studying_voice: 'Studying your writing voice from reference letters…',
  writing: 'Writing cover letter in your voice…',
}

export function CoverLetterPanel({
  listing,
  docxAvailable,
  coverStale,
  busy,
  elapsed,
  renderMarkdown,
  onListingUpdated,
  onError,
  onChanged,
}: CoverLetterPanelProps) {
  const coverLetter = listing.cover_letter
  const coverRunning = coverLetter?.status === 'running'
  const reviewRunning = coverLetter?.review?.status === 'running'
  const revisingRunning = coverLetter?.revising?.status === 'running'
  const anyCoverBusy = busy || coverRunning || reviewRunning || revisingRunning

  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null)
  const [view, setView] = useState<LetterView>('preview')
  const [showDiff, setShowDiff] = useState(false)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [selectedHistoryId, setSelectedHistoryId] = useState<string | null>(null)
  const [showRevise, setShowRevise] = useState(false)
  const [showStyleRules, setShowStyleRules] = useState(false)
  const [showDidntDo, setShowDidntDo] = useState(false)
  const [didntDoDraft, setDidntDoDraft] = useState('')
  const [missingSkills, setMissingSkills] = useState<string[]>([])
  const [missingBusy, setMissingBusy] = useState(false)
  const [showVoiceProfile, setShowVoiceProfile] = useState(false)
  const [styleRules, setStyleRules] = useState<string[]>([])
  const [ruleBusy, setRuleBusy] = useState(false)
  const [instructions, setInstructions] = useState('')
  const [useReview, setUseReview] = useState(true)
  const [copied, setCopied] = useState(false)
  const [materialSaving, setMaterialSaving] = useState(false)
  const [materialSaved, setMaterialSaved] = useState(false)
  const [restoringId, setRestoringId] = useState<string | null>(null)
  const [localBusy, setLocalBusy] = useState<'generate' | 'review' | 'revise' | 'revert' | null>(null)

  useEffect(() => {
    let live = true
    api
      .getProfile()
      .then((p) => {
        if (live) {
          setStyleRules(p?.cover_letter_style_rules ?? [])
          setMissingSkills(p?.missing_skills ?? [])
        }
      })
      .catch(() => {
        // Non-fatal — style rules simply start empty.
      })
    return () => {
      live = false
    }
  }, [])

  // Reveal Show changes and collapse the analysis drawer whenever a fresh AI
  // revision or re-generation replaces a prior draft, while keeping Show changes
  // off by default when simply opening an existing draft.
  const [lastRevisedAt, setLastRevisedAt] = useState<string | undefined>(
    coverLetter?.revised_at,
  )
  const [lastGeneratedAt, setLastGeneratedAt] = useState<string | undefined>(
    coverLetter?.generated_at,
  )
  const revisedLanded = Boolean(
    coverLetter?.revised_at && coverLetter.revised_at !== lastRevisedAt,
  )
  const regeneratedLanded = Boolean(
    coverLetter?.status === 'done' &&
      coverLetter.generated_at &&
      coverLetter.generated_at !== lastGeneratedAt,
  )
  if (revisedLanded || regeneratedLanded) {
    if (revisedLanded) setLastRevisedAt(coverLetter?.revised_at)
    if (regeneratedLanded) setLastGeneratedAt(coverLetter?.generated_at)
    setReviewOpen(false)
    if (coverLetter?.previous_markdown || (coverLetter?.history?.length ?? 0) > 0) {
      setSelectedHistoryId(coverLetter?.history?.[0]?.id ?? null)
      setView('preview')
      setShowDiff(true)
    }
  }

  // Open the analysis drawer automatically when a fresh analysis finishes.
  const [lastAnalyzedAt, setLastAnalyzedAt] = useState<string | undefined>(
    coverLetter?.review?.analyzed_at,
  )
  if (
    coverLetter?.review?.status === 'done' &&
    coverLetter.review.analyzed_at &&
    coverLetter.review.analyzed_at !== lastAnalyzedAt
  ) {
    setLastAnalyzedAt(coverLetter.review.analyzed_at)
    setReviewOpen(true)
  }

  const history = coverLetter?.history ?? []
  const selectedSnapshot =
    history.find((h) => h.id === selectedHistoryId) ?? history[0] ?? null
  const diffBaseMarkdown =
    selectedSnapshot?.markdown ?? coverLetter?.previous_markdown ?? null
  const hasDiffBase = Boolean(diffBaseMarkdown && coverLetter?.markdown)

  const reviewStale = Boolean(
    coverLetter?.review?.status === 'done' &&
      coverLetter.review.draft_hash &&
      coverLetter.draft_hash &&
      coverLetter.review.draft_hash !== coverLetter.draft_hash,
  )
  const hasFreshReview = Boolean(
    coverLetter?.review?.status === 'done' && !reviewStale,
  )
  // Reset useReview cleanly whenever freshness changes (default ON when a fresh
  // analysis exists, OFF when stale so old critiques aren't silently re-applied).
  const [prevFreshReview, setPrevFreshReview] = useState(hasFreshReview)
  if (hasFreshReview !== prevFreshReview) {
    setPrevFreshReview(hasFreshReview)
    setUseReview(hasFreshReview)
  }
  const [prevListingId, setPrevListingId] = useState(listing.id)
  if (listing.id !== prevListingId) {
    setPrevListingId(listing.id)
    setInstructions('')
  }
  const liveWordCount = editing
    ? draft.trim().split(/\s+/).filter(Boolean).length
    : coverLetter?.word_count

  const runGenerate = async (force: boolean) => {
    setLocalBusy('generate')
    onError(null)
    setSaveFeedback(null)
    try {
      onListingUpdated(await api.generateCoverLetter(listing.id, force))
      setEditing(false)
      setInstructions('')
    } catch (e) {
      onError(e instanceof Error ? e.message : 'cover letter generation failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const saveEdit = async () => {
    setSaving(true)
    onError(null)
    setSaveFeedback(null)
    try {
      onListingUpdated(await api.updateListingCoverLetter(listing.id, draft))
      setEditing(false)
      setSaveFeedback('Edits saved — PDF and .docx exports updated.')
      onChanged?.()
    } catch (e) {
      onError(e instanceof Error ? e.message : 'cover letter save failed')
    } finally {
      setSaving(false)
    }
  }

  const runReview = async (inlineMarkdown?: string) => {
    setLocalBusy('review')
    setReviewOpen(true)
    onError(null)
    setSaveFeedback(null)
    try {
      const updated = await api.reviewCoverLetter(
        listing.id,
        inlineMarkdown,
        coverLetter?.review?.status === 'done',
      )
      onListingUpdated(updated)
      if (inlineMarkdown !== undefined) {
        setEditing(false)
        setSaveFeedback('Edits saved and submitted for analysis.')
        onChanged?.()
      }
    } catch (e) {
      onError(e instanceof Error ? e.message : 'cover letter analysis failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const runRevise = async (opts?: { customNotes?: string; includeReview?: boolean }) => {
    setLocalBusy('revise')
    onError(null)
    setSaveFeedback(null)
    try {
      const includeReview =
        opts?.includeReview !== undefined
          ? opts.includeReview
          : hasFreshReview && useReview
      const updated = await api.reviseCoverLetter(
        listing.id,
        {
          instructions: opts?.customNotes ?? instructions,
          use_review: includeReview,
          markdown: editing ? draft : undefined,
        },
        true,
      )
      onListingUpdated(updated)
      setEditing(false)
      setShowRevise(false)
      setReviewOpen(false)
      setInstructions('')
    } catch (e) {
      onError(e instanceof Error ? e.message : 'cover letter revision failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const restoreDraft = async (draftId: string) => {
    setRestoringId(draftId)
    setLocalBusy('revert')
    onError(null)
    setSaveFeedback(null)
    try {
      const updated = await api.restoreCoverLetterDraft(listing.id, draftId)
      onListingUpdated(updated)
      setEditing(false)
      setView('preview')
      setShowDiff(false)
      setSaveFeedback('Restored selected draft (current version saved to history).')
      onChanged?.()
    } catch (e) {
      onError(e instanceof Error ? e.message : 'restore failed')
    } finally {
      setRestoringId(null)
      setLocalBusy(null)
    }
  }

  const revertToPrevious = async () => {
    if (history.length > 0) {
      await restoreDraft(history[0].id)
      return
    }
    if (!coverLetter?.previous_markdown) return
    setLocalBusy('revert')
    onError(null)
    setSaveFeedback(null)
    try {
      const updated = await api.updateListingCoverLetter(
        listing.id,
        coverLetter.previous_markdown,
      )
      onListingUpdated(updated)
      setView('preview')
      setShowDiff(false)
      setSaveFeedback('Reverted to your prior draft.')
      onChanged?.()
    } catch (e) {
      onError(e instanceof Error ? e.message : 'revert failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const addStyleRule = async (rule: string) => {
    setRuleBusy(true)
    onError(null)
    try {
      const res = await api.addCoverLetterRule(rule)
      setStyleRules(res.cover_letter_style_rules)
      setSaveFeedback('Pinned as a standing style rule for all future cover letters.')
    } catch (e) {
      onError(e instanceof Error ? e.message : 'failed to save style rule')
    } finally {
      setRuleBusy(false)
    }
  }

  const removeStyleRule = async (rule: string) => {
    setRuleBusy(true)
    onError(null)
    try {
      const res = await api.removeCoverLetterRule(rule)
      setStyleRules(res.cover_letter_style_rules)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'failed to remove style rule')
    } finally {
      setRuleBusy(false)
    }
  }

  const openDidntDoWith = (seedText?: string) => {
    const selected =
      typeof window !== 'undefined'
        ? window.getSelection()?.toString().trim() ?? ''
        : ''
    const chosen = selected.length >= 3 ? selected : (seedText ?? '').trim()
    if (chosen) {
      setDidntDoDraft(chosen.slice(0, 220))
    }
    setShowDidntDo(true)
  }

  const saveMissingSkill = async (phrase: string) => {
    setMissingBusy(true)
    onError(null)
    try {
      const res = await api.addMissingSkill(phrase)
      setMissingSkills(res.missing_skills)
      setSaveFeedback(
        `Saved "${phrase}" to Profile ("Skills you don't have") — future cover letters and resumes won't claim it.`,
      )
    } catch (e) {
      onError(e instanceof Error ? e.message : 'failed to save skill')
      throw e
    } finally {
      setMissingBusy(false)
    }
  }

  const saveMissingSkillAndFixDraft = async (phrase: string) => {
    await saveMissingSkill(phrase)
    await runRevise({
      customNotes: `I did NOT do this — remove or rewrite any claim/implication of: "${phrase}". Keep only strictly truthful, verifiable experience from my resume.`,
      includeReview: false,
    })
    setShowDidntDo(false)
  }

  const removeMissingSkill = async (phrase: string) => {
    setMissingBusy(true)
    onError(null)
    try {
      const res = await api.removeMissingSkill(phrase)
      setMissingSkills(res.missing_skills)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'failed to remove skill')
    } finally {
      setMissingBusy(false)
    }
  }

  const copyMarkdown = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      onError('Clipboard copy blocked — use Raw .md to copy manually.')
    }
  }

  const saveToMaterials = async () => {
    const markdown = coverLetter?.markdown
    if (!markdown) return
    setMaterialSaving(true)
    onError(null)
    setMaterialSaved(false)
    try {
      await api.createMaterial({
        kind: 'cover_letter',
        filename: `${listing.company} - ${listing.title} (cover letter).md`,
        text: markdown,
        origin: 'generated',
        role: listing.title,
        company: listing.company,
        listing_id: listing.id,
      })
      setMaterialSaved(true)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'failed to save cover letter to materials')
    } finally {
      setMaterialSaving(false)
    }
  }

  const appendRevisionNote = (note: string) => {
    setShowRevise(true)
    setInstructions((prev) => (prev.trim() ? `${prev.trim()}\n- ${note}` : `- ${note}`))
  }

  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        {coverLetter?.status === 'done' && coverLetter.markdown ? (
          <>
            <button
              type="button"
              onClick={() => void runReview(editing ? draft : undefined)}
              disabled={anyCoverBusy || localBusy !== null}
              title="Critique your current draft for score, voice match, gaps, and overstatements without changing your text"
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-sky-500 active:bg-sky-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400 disabled:opacity-50"
            >
              {reviewRunning
                ? 'Analyzing…'
                : coverLetter.review?.status === 'done'
                  ? 'Re-analyze draft'
                  : 'Analyze draft'}
            </button>
            <button
              type="button"
              onClick={() => setShowRevise((v) => !v)}
              aria-expanded={showRevise}
              disabled={anyCoverBusy || localBusy !== null}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-emerald-500 active:bg-emerald-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-emerald-400 disabled:opacity-50"
            >
              {revisingRunning
                ? 'Revising…'
                : hasFreshReview
                  ? 'Revise with feedback'
                  : 'Revise with AI'}
            </button>
            <button
              type="button"
              onClick={() => {
                if (showDidntDo) {
                  setShowDidntDo(false)
                } else {
                  openDidntDoWith()
                }
              }}
              aria-expanded={showDidntDo}
              className="rounded-lg border border-amber-900/70 bg-amber-950/25 px-2.5 py-1.5 text-xs font-medium text-amber-200 transition-colors hover:border-amber-700 hover:bg-amber-950/50"
            >
              I didn&apos;t do this{missingSkills.length > 0 ? ` (${missingSkills.length})` : ''}
            </button>
            <button
              type="button"
              onClick={() => setShowStyleRules((v) => !v)}
              aria-expanded={showStyleRules}
              className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-2.5 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:border-neutral-700 hover:bg-neutral-800"
            >
              Style rules{styleRules.length > 0 ? ` (${styleRules.length})` : ''}
            </button>
            <button
              type="button"
              onClick={() => void runGenerate(true)}
              disabled={anyCoverBusy || localBusy !== null}
              title="Discard this draft structure and write a brand-new cover letter from scratch (current draft is saved to history)"
              className="ml-auto rounded-lg border border-neutral-800 px-2.5 py-1.5 text-xs text-neutral-400 transition-colors hover:border-neutral-700 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-50"
            >
              {coverRunning
                ? COVER_STAGES[coverLetter?.stage ?? ''] ?? 'Writing cover letter…'
                : 'Re-generate from scratch'}
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => void runGenerate(false)}
              disabled={anyCoverBusy || localBusy !== null}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-emerald-500 active:bg-emerald-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-emerald-400 disabled:opacity-50"
            >
              {coverRunning
                ? COVER_STAGES[coverLetter?.stage ?? ''] ?? 'Writing cover letter…'
                : 'Generate cover letter'}
            </button>
            <button
              type="button"
              onClick={() => {
                if (showDidntDo) {
                  setShowDidntDo(false)
                } else {
                  openDidntDoWith()
                }
              }}
              aria-expanded={showDidntDo}
              className="rounded-lg border border-amber-900/70 bg-amber-950/25 px-2.5 py-1.5 text-xs font-medium text-amber-200 transition-colors hover:border-amber-700 hover:bg-amber-950/50"
            >
              I didn&apos;t do this{missingSkills.length > 0 ? ` (${missingSkills.length})` : ''}
            </button>
            <button
              type="button"
              onClick={() => setShowStyleRules((v) => !v)}
              aria-expanded={showStyleRules}
              className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-2.5 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:border-neutral-700 hover:bg-neutral-800"
            >
              Style rules{styleRules.length > 0 ? ` (${styleRules.length})` : ''}
            </button>
          </>
        )}
      </div>

      {showDidntDo && (
        <CoverLetterDisclaimers
          missingSkills={missingSkills}
          draftClaim={didntDoDraft}
          onDraftClaimChange={setDidntDoDraft}
          busy={missingBusy || anyCoverBusy || localBusy !== null}
          canRevise={Boolean(coverLetter?.status === 'done' && coverLetter.markdown)}
          onSaveOnly={saveMissingSkill}
          onSaveAndFixDraft={saveMissingSkillAndFixDraft}
          onRemove={removeMissingSkill}
          onClose={() => setShowDidntDo(false)}
        />
      )}

      {showStyleRules && (
        <CoverLetterStyleRules
          rules={styleRules}
          busy={ruleBusy}
          onAdd={addStyleRule}
          onRemove={removeStyleRule}
        />
      )}

      {saveFeedback && (
        <p role="status" aria-live="polite" className="text-xs text-emerald-400">
          {saveFeedback}
        </p>
      )}

      {coverRunning ? (
        <p role="status" aria-live="polite" className="text-sm text-neutral-400">
          {COVER_STAGES[coverLetter?.stage ?? ''] ?? 'Writing cover letter…'}
          {elapsed(coverLetter?.started_at) !== null &&
            ` · ${elapsed(coverLetter?.started_at)}s elapsed`}
        </p>
      ) : coverLetter?.status === 'error' ? (
        <p role="alert" className="text-sm text-red-400">
          Cover letter failed: {coverLetter.error ?? 'unknown error'}
        </p>
      ) : coverLetter?.status === 'done' && coverLetter.markdown ? (
        <section className="flex flex-col gap-3">
          {revisingRunning && (
            <div
              role="status"
              aria-live="polite"
              className="rounded-lg border border-sky-900/70 bg-sky-950/30 p-3 text-xs text-sky-200"
            >
              Polishing your cover letter while preserving your edits…
              {elapsed(coverLetter.revising?.started_at) !== null &&
                ` · ${elapsed(coverLetter.revising?.started_at)}s elapsed`}
            </div>
          )}

          {coverLetter.revising?.status === 'error' && (
            <div
              role="alert"
              className="rounded-lg border border-red-900/70 bg-red-950/30 p-3 text-xs text-red-300"
            >
              Revision failed (your current draft was kept intact):{' '}
              {coverLetter.revising.error ?? 'unknown error'}
            </div>
          )}

          {showRevise && (
            <div className="flex flex-col gap-2.5 rounded-lg border border-neutral-800 bg-neutral-900/70 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label
                  htmlFor={`cl-revise-notes-${listing.id}`}
                  className="font-medium text-neutral-200"
                >
                  Revision instructions (optional)
                </label>
                <span className="text-neutral-500">
                  Keeps up to 3 recent drafts so you can diff or restore anytime.
                </span>
              </div>
              <textarea
                id={`cl-revise-notes-${listing.id}`}
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
                rows={3}
                placeholder="e.g., Tighten paragraph 2, emphasize clinical trial timelines, keep my opening sentence verbatim…"
                className="w-full rounded-md border border-neutral-800 bg-neutral-950 p-2.5 text-xs text-neutral-200 outline-none placeholder:text-neutral-600 focus:ring-1 focus:ring-sky-500"
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                {hasFreshReview ? (
                  <label className="flex items-center gap-1.5 text-neutral-300">
                    <input
                      type="checkbox"
                      checked={useReview}
                      onChange={(e) => setUseReview(e.target.checked)}
                      className="rounded border-neutral-700 bg-neutral-950"
                    />
                    Apply all draft analysis feedback
                  </label>
                ) : coverLetter.review?.status === 'done' ? (
                  <span className="text-amber-300/90">
                    Draft analysis is from an earlier draft — re-analyze to refresh feedback.
                  </span>
                ) : (
                  <span className="text-neutral-500">
                    Tip: run Analyze draft first to feed specific critique notes into revision.
                  </span>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  {instructions.trim().length >= 3 && (
                    <button
                      type="button"
                      disabled={ruleBusy}
                      onClick={() => void addStyleRule(instructions.trim())}
                      className="rounded border border-sky-800/80 px-2.5 py-1 text-sky-300 transition-colors hover:bg-sky-950/60 disabled:opacity-50"
                      title="Save this note to your Profile so every future cover letter follows it"
                    >
                      {ruleBusy ? 'Pinning…' : 'Pin as style rule'}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setShowRevise(false)}
                    className="rounded px-2.5 py-1 text-neutral-400 hover:bg-neutral-800"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={() => void runRevise()}
                    disabled={anyCoverBusy || localBusy !== null}
                    className="rounded bg-emerald-600 px-3 py-1 font-medium text-white transition-colors hover:bg-emerald-500 active:bg-emerald-700 disabled:opacity-50"
                  >
                    {revisingRunning
                      ? 'Revising…'
                      : hasFreshReview && useReview
                        ? 'Revise with feedback'
                        : 'Apply AI revision'}
                  </button>
                </div>
              </div>
            </div>
          )}

          {coverLetter.review && (
            <CoverLetterReviewCard
              review={coverLetter.review}
              stale={reviewStale}
              open={reviewOpen}
              onToggleOpen={() => setReviewOpen((v) => !v)}
              elapsedSeconds={elapsed(coverLetter.review.started_at)}
              onUseSuggestion={appendRevisionNote}
              onFlagDidntDo={(phrase) => openDidntDoWith(phrase)}
            />
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-md border border-neutral-800 bg-neutral-900 p-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false)
                    setView('preview')
                  }}
                  aria-pressed={view === 'preview'}
                  className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                    view === 'preview'
                      ? 'bg-neutral-800 font-medium text-neutral-100'
                      : 'text-neutral-400 hover:text-neutral-200'
                  }`}
                >
                  Preview
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false)
                    setView('raw')
                  }}
                  aria-pressed={view === 'raw'}
                  className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                    view === 'raw'
                      ? 'bg-neutral-800 font-medium text-neutral-100'
                      : 'text-neutral-400 hover:text-neutral-200'
                  }`}
                >
                  Raw .md
                </button>
              </div>

              {view === 'preview' && (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      if (!editing) setDraft(coverLetter.markdown ?? '')
                      setEditing((v) => !v)
                    }}
                    aria-pressed={editing}
                    className={`rounded-md border px-2.5 py-1 font-medium transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                      editing
                        ? 'border-sky-600 bg-sky-950/50 text-sky-200 hover:bg-sky-950/70'
                        : 'border-neutral-700 bg-neutral-900 text-neutral-300 hover:bg-neutral-800 hover:text-neutral-100'
                    }`}
                  >
                    {editing ? 'Done editing' : 'Edit'}
                  </button>
                  {!editing && hasDiffBase && (
                    <button
                      type="button"
                      role="switch"
                      aria-checked={showDiff}
                      onClick={() => setShowDiff((v) => !v)}
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 font-medium transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                        showDiff
                          ? 'border-amber-700/80 bg-amber-950/50 text-amber-200 hover:bg-amber-950/70'
                          : 'border-neutral-700 bg-neutral-900 text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200'
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className={`inline-block h-2 w-2 rounded-full ${
                          showDiff ? 'bg-amber-400' : 'bg-neutral-600'
                        }`}
                      />
                      Show changes
                    </button>
                  )}
                </>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {hasDiffBase && (
                <button
                  type="button"
                  onClick={() => void revertToPrevious()}
                  disabled={anyCoverBusy || localBusy !== null}
                  className="rounded border border-amber-800/80 px-2 py-1 text-amber-300 transition-colors hover:bg-amber-950/60 disabled:opacity-50"
                >
                  {localBusy === 'revert' ? 'Reverting…' : 'Revert to prior draft'}
                </button>
              )}
              <a
                href={api.listingCoverLetterPdfUrl(listing.id)}
                target="_blank"
                rel="noreferrer"
                className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 transition-colors hover:bg-neutral-800"
              >
                View PDF
              </a>
              {docxAvailable && (
                <a
                  href={api.listingCoverLetterDocxUrl(listing.id)}
                  className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 transition-colors hover:bg-neutral-800"
                >
                  Download .docx
                </a>
              )}
              <button
                type="button"
                onClick={() => void saveToMaterials()}
                disabled={materialSaving}
                className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 transition-colors hover:bg-neutral-800 disabled:opacity-50"
              >
                {materialSaving
                  ? 'Saving…'
                  : materialSaved
                    ? 'Saved to materials ✓'
                    : 'Save to materials'}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-400">
            {liveWordCount != null && (
              <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-neutral-300">
                {liveWordCount} words
              </span>
            )}
            {coverLetter.references && coverLetter.references.length > 0 && (
              <span
                className="rounded-full bg-emerald-950/70 px-2 py-0.5 text-emerald-300"
                title={coverLetter.references.join('\n')}
              >
                Styled from {coverLetter.references.length} reference letter
                {coverLetter.references.length === 1 ? '' : 's'}
              </span>
            )}
            {coverLetter.used_match_report && (
              <span className="rounded-full bg-sky-950/70 px-2 py-0.5 text-sky-300">
                Grounded in match report
              </span>
            )}
            {coverLetter.voice_profile && (
              <button
                type="button"
                onClick={() => setShowVoiceProfile((v) => !v)}
                aria-expanded={showVoiceProfile}
                className="rounded-full border border-neutral-700 bg-neutral-900 px-2 py-0.5 text-neutral-300 transition-colors hover:border-sky-600 hover:text-sky-300"
              >
                {showVoiceProfile ? 'Hide voice notes' : 'Detected voice notes'}
              </button>
            )}
            {coverLetter.edited_at && (
              <span className="text-neutral-500">Hand-edited</span>
            )}
          </div>

          {showVoiceProfile && coverLetter.voice_profile && (
            <div className="rounded-lg border border-neutral-800 bg-neutral-900/60 p-3 text-xs leading-relaxed text-neutral-300">
              <div className="mb-1 font-medium text-neutral-200">
                Voice brief extracted from your reference letters
              </div>
              <pre className="whitespace-pre-wrap font-sans text-xs text-neutral-300">
                {coverLetter.voice_profile}
              </pre>
            </div>
          )}

          {coverStale && (
            <p className="text-xs text-amber-400">
              Resume changed since this was generated — re-generate or re-analyze for the
              current resume.
            </p>
          )}

          {editing ? (
            <div className="flex flex-col gap-2">
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                rows={16}
                aria-label="Edit cover letter draft"
                className="w-full rounded-lg border border-neutral-800 bg-neutral-950 p-3 font-mono text-xs leading-relaxed text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
              />
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void saveEdit()}
                  disabled={saving || localBusy !== null}
                  className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-sky-500 active:bg-sky-700 disabled:opacity-50"
                >
                  {saving ? 'Saving…' : 'Save edits'}
                </button>
                <button
                  type="button"
                  onClick={() => void runReview(draft)}
                  disabled={saving || anyCoverBusy || localBusy !== null}
                  className="rounded-lg bg-emerald-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-emerald-600 active:bg-emerald-800 disabled:opacity-50"
                >
                  {reviewRunning ? 'Analyzing…' : 'Save & Analyze'}
                </button>
                <button
                  type="button"
                  onClick={() => setEditing(false)}
                  className="rounded-lg px-3 py-1.5 text-sm text-neutral-400 hover:bg-neutral-800"
                >
                  Cancel
                </button>
                <span className="text-xs text-neutral-500">
                  Saved edits update PDF and .docx exports immediately.
                </span>
              </div>
            </div>
          ) : view === 'raw' ? (
            <div className="overflow-hidden rounded-lg border border-neutral-800 bg-neutral-950">
              <div className="flex items-center justify-between border-b border-neutral-800 px-3 py-1.5 text-xs">
                <span className="text-neutral-500">Markdown source</span>
                <button
                  type="button"
                  onClick={() => void copyMarkdown(coverLetter.markdown ?? '')}
                  className="rounded border border-neutral-700 px-2 py-0.5 text-neutral-200 transition-colors hover:bg-neutral-800 active:bg-neutral-700"
                >
                  {copied ? 'Copied ✓' : 'Copy all'}
                </button>
              </div>
              <pre className="max-h-96 overflow-auto whitespace-pre-wrap p-4 font-mono text-xs leading-relaxed text-neutral-300">
                {coverLetter.markdown}
              </pre>
            </div>
          ) : showDiff && diffBaseMarkdown ? (
            <ResumeDiff
              sourceText={diffBaseMarkdown}
              tailoredMarkdown={coverLetter.markdown}
              emptyLabel="No text differences from the selected prior draft."
            />
          ) : (
            <div className="rounded-lg border border-neutral-800 bg-neutral-950 p-5">
              {renderMarkdown(coverLetter.markdown)}
            </div>
          )}

          {history.length > 0 && (
            <CoverLetterHistoryBar
              history={history}
              selectedId={selectedHistoryId}
              busy={anyCoverBusy || localBusy !== null}
              restoringId={restoringId}
              onSelectDiff={(id) => {
                setSelectedHistoryId(id)
                setEditing(false)
                setView('preview')
                setShowDiff(true)
              }}
              onRestore={(id) => void restoreDraft(id)}
            />
          )}
        </section>
      ) : (
        <p className="text-sm text-neutral-500">
          No cover letter yet — generates a tailored draft from the job description,
          your resume, and past letters as style references.
        </p>
      )}
    </div>
  )
}
