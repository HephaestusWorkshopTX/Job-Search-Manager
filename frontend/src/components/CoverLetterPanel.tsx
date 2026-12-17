import { useState, type ReactNode } from 'react'
import { api } from '../api'
import type { JobListing } from '../types'
import { CoverLetterReviewCard } from './CoverLetterReviewCard'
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

type LetterView = 'preview' | 'diff' | 'raw'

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
  const [showRevise, setShowRevise] = useState(false)
  const [instructions, setInstructions] = useState('')
  const [useReview, setUseReview] = useState(true)
  const [copied, setCopied] = useState(false)
  const [materialSaving, setMaterialSaving] = useState(false)
  const [materialSaved, setMaterialSaved] = useState(false)
  const [localBusy, setLocalBusy] = useState<'generate' | 'review' | 'revise' | 'revert' | null>(null)

  // Automatically reveal the word-level Diff whenever a fresh AI revision lands.
  const [lastRevisedAt, setLastRevisedAt] = useState<string | undefined>(
    coverLetter?.revised_at,
  )
  if (coverLetter?.revised_at && coverLetter.revised_at !== lastRevisedAt) {
    setLastRevisedAt(coverLetter.revised_at)
    if (coverLetter.previous_markdown) {
      setView('diff')
    }
  }

  const hasPrevious = Boolean(coverLetter?.previous_markdown && coverLetter?.markdown)
  const reviewStale = Boolean(
    coverLetter?.review?.status === 'done' &&
      coverLetter.review.draft_hash &&
      coverLetter.draft_hash &&
      coverLetter.review.draft_hash !== coverLetter.draft_hash,
  )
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
      const updated = await api.reviseCoverLetter(
        listing.id,
        {
          instructions: opts?.customNotes ?? instructions,
          use_review: opts?.includeReview ?? useReview,
          markdown: editing ? draft : undefined,
        },
        true,
      )
      onListingUpdated(updated)
      setEditing(false)
      setShowRevise(false)
    } catch (e) {
      onError(e instanceof Error ? e.message : 'cover letter revision failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const revertToPrevious = async () => {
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
      setSaveFeedback('Reverted to your prior draft.')
      onChanged?.()
    } catch (e) {
      onError(e instanceof Error ? e.message : 'revert failed')
    } finally {
      setLocalBusy(null)
    }
  }

  const copyMarkdown = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      onError('Clipboard copy blocked — use View .md to copy manually.')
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
        <button
          type="button"
          onClick={() => void runGenerate(coverLetter?.status === 'done')}
          disabled={anyCoverBusy || localBusy !== null}
          className="rounded-lg bg-emerald-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-emerald-600 active:bg-emerald-800 focus-visible:outline focus-visible:outline-1 focus-visible:outline-emerald-400 disabled:opacity-50"
        >
          {coverRunning
            ? 'Writing cover letter…'
            : coverLetter?.status === 'done'
              ? 'Re-generate from scratch'
              : 'Generate cover letter'}
        </button>

        {coverLetter?.status === 'done' && coverLetter.markdown && (
          <>
            <button
              type="button"
              onClick={() => void runReview(editing ? draft : undefined)}
              disabled={anyCoverBusy || localBusy !== null}
              className="rounded-lg bg-sky-700 px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-sky-600 active:bg-sky-800 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400 disabled:opacity-50"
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
              className="rounded-lg border border-neutral-700 bg-neutral-900 px-3 py-1.5 text-sm font-medium text-neutral-200 transition-colors hover:bg-neutral-800 active:bg-neutral-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400 disabled:opacity-50"
            >
              {revisingRunning ? 'Revising…' : 'Revise with AI'}
            </button>
          </>
        )}
      </div>

      {saveFeedback && (
        <p role="status" aria-live="polite" className="text-xs text-emerald-400">
          {saveFeedback}
        </p>
      )}

      {coverRunning ? (
        <p role="status" aria-live="polite" className="text-sm text-neutral-400">
          Writing cover letter…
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
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor={`cl-revise-notes-${listing.id}`}
                  className="font-medium text-neutral-200"
                >
                  Revision instructions (optional)
                </label>
                <span className="text-neutral-500">
                  Keeps your prior draft so you can diff or revert.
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
                {coverLetter.review?.status === 'done' ? (
                  <label className="flex items-center gap-1.5 text-neutral-300">
                    <input
                      type="checkbox"
                      checked={useReview}
                      onChange={(e) => setUseReview(e.target.checked)}
                      className="rounded border-neutral-700 bg-neutral-950"
                    />
                    Include latest draft analysis feedback
                  </label>
                ) : (
                  <span className="text-neutral-500">
                    Tip: run Analyze draft first to feed specific critique notes into revision.
                  </span>
                )}
                <div className="flex items-center gap-2">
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
                    className="rounded bg-sky-600 px-3 py-1 font-medium text-white transition-colors hover:bg-sky-500 active:bg-sky-700 disabled:opacity-50"
                  >
                    {revisingRunning ? 'Revising…' : 'Apply AI revision'}
                  </button>
                </div>
              </div>
            </div>
          )}

          {coverLetter.review && (
            <CoverLetterReviewCard
              review={coverLetter.review}
              stale={reviewStale}
              elapsedSeconds={elapsed(coverLetter.review.started_at)}
              onUseSuggestion={appendRevisionNote}
              onApplyAllWithAi={() =>
                void runRevise({ customNotes: instructions, includeReview: true })
              }
              revising={revisingRunning || localBusy === 'revise'}
            />
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="inline-flex rounded-md border border-neutral-800 bg-neutral-900 p-0.5">
              <button
                type="button"
                onClick={() => {
                  setEditing(false)
                  setView('preview')
                }}
                aria-pressed={!editing && view === 'preview'}
                className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                  !editing && view === 'preview'
                    ? 'bg-neutral-800 font-medium text-neutral-100'
                    : 'text-neutral-400 hover:text-neutral-200'
                }`}
              >
                Preview
              </button>
              <button
                type="button"
                onClick={() => {
                  if (!editing) setDraft(coverLetter.markdown ?? '')
                  setEditing(true)
                }}
                aria-pressed={editing}
                className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                  editing
                    ? 'bg-neutral-800 font-medium text-neutral-100'
                    : 'text-neutral-400 hover:text-neutral-200'
                }`}
              >
                Edit
              </button>
              {hasPrevious && (
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false)
                    setView('diff')
                  }}
                  aria-pressed={!editing && view === 'diff'}
                  className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                    !editing && view === 'diff'
                      ? 'bg-neutral-800 font-medium text-neutral-100'
                      : 'text-neutral-400 hover:text-neutral-200'
                  }`}
                >
                  Diff
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setEditing(false)
                  setView('raw')
                }}
                aria-pressed={!editing && view === 'raw'}
                className={`rounded px-2.5 py-1 transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
                  !editing && view === 'raw'
                    ? 'bg-neutral-800 font-medium text-neutral-100'
                    : 'text-neutral-400 hover:text-neutral-200'
                }`}
              >
                Raw .md
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {hasPrevious && (
                <button
                  type="button"
                  onClick={() => void revertToPrevious()}
                  disabled={anyCoverBusy || localBusy !== null}
                  className="rounded border border-amber-800/80 px-2 py-1 text-amber-300 transition-colors hover:bg-amber-950/60 disabled:opacity-50"
                >
                  {localBusy === 'revert' ? 'Reverting…' : 'Revert to prior draft'}
                </button>
              )}
              <button
                type="button"
                onClick={() => void copyMarkdown(coverLetter.markdown ?? '')}
                className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 transition-colors hover:bg-neutral-800 active:bg-neutral-700"
              >
                {copied ? 'Copied ✓' : 'Copy .md'}
              </button>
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
            {coverLetter.edited_at && (
              <span className="text-neutral-500">Hand-edited</span>
            )}
          </div>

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
          ) : view === 'diff' && coverLetter.previous_markdown ? (
            <ResumeDiff
              sourceText={coverLetter.previous_markdown}
              tailoredMarkdown={coverLetter.markdown}
              emptyLabel="No text differences from your prior draft."
            />
          ) : view === 'raw' ? (
            <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border border-neutral-800 bg-neutral-950 p-4 font-mono text-xs leading-relaxed text-neutral-300">
              {coverLetter.markdown}
            </pre>
          ) : (
            <div className="rounded-lg border border-neutral-800 bg-neutral-950 p-4">
              {renderMarkdown(coverLetter.markdown)}
            </div>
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
