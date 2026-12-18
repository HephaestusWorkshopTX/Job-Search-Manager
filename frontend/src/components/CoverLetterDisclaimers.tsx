import { useState } from 'react'

interface CoverLetterDisclaimersProps {
  missingSkills: string[]
  draftClaim: string
  onDraftClaimChange: (value: string) => void
  busy: boolean
  canRevise: boolean
  fixButtonLabel?: string
  fixingButtonLabel?: string
  onSaveOnly: (phrase: string) => Promise<void>
  onSaveAndFixDraft: (phrase: string) => Promise<void>
  onRemove: (phrase: string) => Promise<void>
  onClose: () => void
}

export function CoverLetterDisclaimers({
  missingSkills,
  draftClaim,
  onDraftClaimChange,
  busy,
  canRevise,
  fixButtonLabel = 'Save & remove from draft',
  fixingButtonLabel = 'Updating draft…',
  onSaveOnly,
  onSaveAndFixDraft,
  onRemove,
  onClose,
}: CoverLetterDisclaimersProps) {
  const [submitting, setSubmitting] = useState<'save' | 'fix' | null>(null)
  const trimmed = draftClaim.trim()
  const disabled = busy || submitting !== null || trimmed.length < 3

  const handleSave = async () => {
    if (disabled) return
    setSubmitting('save')
    try {
      await onSaveOnly(trimmed)
      onDraftClaimChange('')
    } finally {
      setSubmitting(null)
    }
  }

  const handleSaveAndFix = async () => {
    if (disabled) return
    setSubmitting('fix')
    try {
      await onSaveAndFixDraft(trimmed)
      onDraftClaimChange('')
    } finally {
      setSubmitting(null)
    }
  }

  return (
    <div className="flex flex-col gap-2.5 rounded-lg border border-amber-900/70 bg-amber-950/20 p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-amber-200">
            I didn&apos;t do this (Skills you don&apos;t have)
          </span>
          <span className="text-neutral-400">
            Saved to your Profile — blocked from cover letters, tailored resumes, and match reports.
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded px-2 py-0.5 text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200"
        >
          Hide
        </button>
      </div>

      <div className="flex flex-col gap-2">
        <input
          type="text"
          value={draftClaim}
          onChange={(e) => onDraftClaimChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              void handleSave()
            }
          }}
          placeholder="Trim to the overstated skill or claim (e.g., clinical trial budgets, genomic dry-lab pipelines)…"
          aria-label="Claim or skill I didn't do"
          className="w-full rounded-md border border-neutral-800 bg-neutral-950 px-2.5 py-1.5 text-xs text-neutral-200 outline-none placeholder:text-neutral-600 focus:ring-1 focus:ring-amber-500"
        />
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={disabled}
            onClick={() => void handleSave()}
            className="rounded-md border border-amber-700/80 bg-amber-950/60 px-2.5 py-1 font-medium text-amber-200 transition-colors hover:bg-amber-900/60 active:bg-amber-900 disabled:opacity-50"
          >
            {submitting === 'save' ? 'Saving…' : "Save (I didn't do this)"}
          </button>
          {canRevise && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => void handleSaveAndFix()}
              className="rounded-md bg-amber-600 px-2.5 py-1 font-medium text-neutral-950 transition-colors hover:bg-amber-500 active:bg-amber-700 disabled:opacity-50"
            >
              {submitting === 'fix' ? fixingButtonLabel : fixButtonLabel}
            </button>
          )}
          <span className="text-neutral-500">
            Tip: highlight any overstated phrase in the letter before clicking &ldquo;I didn&apos;t do this&rdquo;.
          </span>
        </div>
      </div>

      {missingSkills.length > 0 && (
        <div className="border-t border-amber-900/40 pt-2">
          <div className="mb-1.5 text-neutral-400">
            Currently blocked on your Profile ({missingSkills.length}):
          </div>
          <ul className="flex flex-wrap gap-1.5">
            {missingSkills.map((skill) => (
              <li
                key={skill}
                className="inline-flex items-center gap-1.5 rounded-full border border-amber-900/70 bg-neutral-950/80 px-2.5 py-0.5 text-amber-200"
              >
                <span>{skill}</span>
                <button
                  type="button"
                  aria-label={`Remove blocked skill: ${skill}`}
                  disabled={busy}
                  onClick={() => void onRemove(skill)}
                  className="rounded-full px-1 text-amber-400 transition-colors hover:bg-amber-900/70 hover:text-white disabled:opacity-50"
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
