import type { CoverLetterReview } from '../types'

interface CoverLetterReviewCardProps {
  review: CoverLetterReview
  stale: boolean
  open: boolean
  onToggleOpen: () => void
  elapsedSeconds: number | null
  onUseSuggestion: (note: string) => void
  onApplyAllWithAi: () => void
  onFlagDidntDo?: (phrase: string) => void
  revising: boolean
}

function scoreStyle(score: number): string {
  if (score >= 85) return 'bg-emerald-950/80 text-emerald-300 border-emerald-800/70'
  if (score >= 70) return 'bg-sky-950/80 text-sky-300 border-sky-800/70'
  return 'bg-amber-950/80 text-amber-300 border-amber-800/70'
}

export function CoverLetterReviewCard({
  review,
  stale,
  open,
  onToggleOpen,
  elapsedSeconds,
  onUseSuggestion,
  onApplyAllWithAi,
  onFlagDidntDo,
  revising,
}: CoverLetterReviewCardProps) {
  if (review.status === 'running') {
    return (
      <div
        role="status"
        aria-live="polite"
        className="rounded-lg border border-sky-900/70 bg-sky-950/30 p-3 text-xs text-sky-200"
      >
        Analyzing cover letter against the posting, your resume, and style references…
        {elapsedSeconds !== null && ` · ${elapsedSeconds}s elapsed`}
      </div>
    )
  }

  if (review.status === 'error') {
    return (
      <div
        role="alert"
        className="rounded-lg border border-red-900/70 bg-red-950/30 p-3 text-xs text-red-300"
      >
        Cover letter analysis failed: {review.error ?? 'unknown error'}
      </div>
    )
  }

  const score = review.overall_score ?? 0
  const strengths = review.strengths ?? []
  const covered = review.covered_priorities ?? []
  const missed = review.missed_priorities ?? []
  const flags = review.cliches_or_flags ?? []
  const suggestions = review.suggestions ?? []
  const goodCount = strengths.length + covered.length
  const gapCount = missed.length + flags.length

  return (
    <section className="rounded-lg border border-neutral-800 bg-neutral-900/60 text-xs">
      <div
        className={`flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 ${
          open ? 'border-b border-neutral-800' : ''
        }`}
      >
        <button
          type="button"
          aria-expanded={open}
          onClick={onToggleOpen}
          className="flex min-w-0 flex-1 flex-col gap-1 text-left focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span aria-hidden="true" className="text-[10px] text-neutral-400">
              {open ? '▾' : '▸'}
            </span>
            <span className="font-semibold text-neutral-100">Draft analysis</span>
            <span
              className={`rounded-full border px-2 py-0.5 font-semibold ${scoreStyle(score)}`}
            >
              {score}/100
            </span>
            {!open && (
              <span className="text-[11px] text-neutral-400">
                {goodCount > 0 && `${goodCount} working well`}
                {goodCount > 0 && (gapCount > 0 || suggestions.length > 0) && ' · '}
                {gapCount > 0 && `${gapCount} gap${gapCount === 1 ? '' : 's'}`}
                {gapCount > 0 && suggestions.length > 0 && ' · '}
                {suggestions.length > 0 &&
                  `${suggestions.length} edit${suggestions.length === 1 ? '' : 's'}`}
              </span>
            )}
            {stale && (
              <span className="rounded-full bg-amber-950/80 px-2 py-0.5 text-amber-300">
                Edited since analysis — re-analyze to refresh
              </span>
            )}
          </div>
          {!open && review.summary && (
            <p className="line-clamp-1 pl-4 text-neutral-400">{review.summary}</p>
          )}
        </button>

        <div className="flex shrink-0 items-center gap-2">
          {open && suggestions.length > 0 && (
            <button
              type="button"
              onClick={onApplyAllWithAi}
              disabled={revising}
              className="rounded-md bg-sky-700 px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-sky-600 active:bg-sky-800 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400 disabled:opacity-50"
            >
              {revising ? 'Revising…' : 'Revise using this feedback'}
            </button>
          )}
          <button
            type="button"
            onClick={onToggleOpen}
            className="rounded border border-neutral-800 px-2 py-1 text-[11px] text-neutral-400 transition-colors hover:bg-neutral-800 hover:text-neutral-200"
          >
            {open ? 'Hide' : 'Details'}
          </button>
        </div>
      </div>

      {open && (
        <div className="flex flex-col gap-3 p-4">
          {review.summary && (
            <p className="leading-relaxed text-neutral-200">{review.summary}</p>
          )}

          <div className="grid gap-2 sm:grid-cols-2">
            {review.voice_match && (
              <div className="rounded-md border border-neutral-800/80 bg-neutral-950/70 p-2.5">
                <div className="mb-1 font-medium text-neutral-400">Voice match</div>
                <p className="leading-relaxed text-neutral-300">{review.voice_match}</p>
              </div>
            )}
            {review.length_assessment && (
              <div className="rounded-md border border-neutral-800/80 bg-neutral-950/70 p-2.5">
                <div className="mb-1 font-medium text-neutral-400">Length &amp; pacing</div>
                <p className="leading-relaxed text-neutral-300">
                  {review.length_assessment}
                </p>
              </div>
            )}
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            {(strengths.length > 0 || covered.length > 0) && (
              <div className="flex flex-col gap-1.5">
                <div className="font-medium text-emerald-300">Working well</div>
                <ul className="flex flex-col gap-1 text-neutral-300">
                  {covered.map((item, idx) => (
                    <li key={`cov-${idx}`} className="flex items-start justify-between gap-1.5">
                      <span className="flex gap-1.5">
                        <span className="select-none text-emerald-400">✓</span>
                        <span>{item}</span>
                      </span>
                      {onFlagDidntDo && (
                        <button
                          type="button"
                          onClick={() => onFlagDidntDo(item)}
                          className="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-amber-400/80 transition-colors hover:bg-amber-950/60 hover:text-amber-200"
                        >
                          I didn&apos;t do this
                        </button>
                      )}
                    </li>
                  ))}
                  {strengths.map((item, idx) => (
                    <li key={`str-${idx}`} className="flex gap-1.5">
                      <span className="select-none text-emerald-400">•</span>
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {(missed.length > 0 || flags.length > 0) && (
              <div className="flex flex-col gap-1.5">
                <div className="font-medium text-amber-300">Gaps &amp; phrasing flags</div>
                <ul className="flex flex-col gap-1 text-neutral-300">
                  {missed.map((item, idx) => (
                    <li key={`miss-${idx}`} className="flex items-start justify-between gap-1.5">
                      <span className="flex gap-1.5">
                        <span className="select-none text-amber-400">△</span>
                        <span>{item}</span>
                      </span>
                      {onFlagDidntDo && (
                        <button
                          type="button"
                          onClick={() => onFlagDidntDo(item)}
                          className="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-amber-400/80 transition-colors hover:bg-amber-950/60 hover:text-amber-200"
                        >
                          I didn&apos;t do this
                        </button>
                      )}
                    </li>
                  ))}
                  {flags.map((item, idx) => (
                    <li key={`flag-${idx}`} className="flex gap-1.5">
                      <span className="select-none text-red-400">!</span>
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>

          {suggestions.length > 0 && (
            <div className="flex flex-col gap-2 border-t border-neutral-800 pt-2.5">
              <div className="font-medium text-neutral-200">Suggested edits</div>
              <ul className="flex flex-col gap-2">
                {suggestions.map((s, idx) => (
                  <li
                    key={idx}
                    className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-neutral-800 bg-neutral-950/70 p-2.5"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="font-medium text-sky-300">{s.target}</div>
                      {s.issue && <p className="text-neutral-400">{s.issue}</p>}
                      {s.suggestion && (
                        <p className="text-neutral-200">{s.suggestion}</p>
                      )}
                    </div>
                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      {onFlagDidntDo && (
                        <button
                          type="button"
                          onClick={() => onFlagDidntDo(s.suggestion || s.issue)}
                          className="rounded border border-amber-900/70 px-2 py-1 text-xs text-amber-300 transition-colors hover:bg-amber-950/60"
                        >
                          I didn&apos;t do this
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          onUseSuggestion(`${s.target}: ${s.suggestion || s.issue}`)
                        }
                        className="rounded border border-neutral-700 px-2 py-1 text-xs text-neutral-300 transition-colors hover:bg-neutral-800 active:bg-neutral-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400"
                      >
                        + Revision note
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
