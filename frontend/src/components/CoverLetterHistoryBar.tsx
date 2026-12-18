import type { CoverLetterDraftSnapshot } from '../types'

interface CoverLetterHistoryBarProps {
  history: CoverLetterDraftSnapshot[]
  selectedId: string | null
  busy: boolean
  restoringId: string | null
  onSelectDiff: (draftId: string) => void
  onRestore: (draftId: string) => void
}

const SOURCE_LABELS: Record<string, string> = {
  generated: 'Generated',
  edited: 'Hand-edited',
  revised: 'AI-revised',
  restored: 'Restored',
}

export function CoverLetterHistoryBar({
  history,
  selectedId,
  busy,
  restoringId,
  onSelectDiff,
  onRestore,
}: CoverLetterHistoryBarProps) {
  if (history.length === 0) return null

  return (
    <div className="flex flex-col gap-1.5 rounded-lg border border-neutral-800/80 bg-neutral-900/40 p-2.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-neutral-300">
          Previous drafts (most recent {history.length})
        </span>
        <span className="text-neutral-500">Compare in Diff or restore any snapshot</span>
      </div>
      <ul className="flex flex-col gap-1.5">
        {history.map((snap, idx) => {
          const isSelected = selectedId === snap.id || (!selectedId && idx === 0)
          return (
            <li
              key={snap.id}
              className={`flex flex-wrap items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 ${
                isSelected
                  ? 'border-sky-800/80 bg-sky-950/25'
                  : 'border-neutral-800/80 bg-neutral-950/60'
              }`}
            >
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="font-medium text-neutral-200">
                  #{idx + 1} · {SOURCE_LABELS[snap.source] ?? snap.source}
                </span>
                {snap.word_count != null && (
                  <span className="text-neutral-400">{snap.word_count}w</span>
                )}
                {snap.score != null && (
                  <span className="rounded-full bg-neutral-800 px-1.5 py-0.5 text-neutral-300">
                    {snap.score}/100
                  </span>
                )}
                {snap.notes && (
                  <span
                    className="max-w-xs truncate text-neutral-400"
                    title={snap.notes}
                  >
                    &ldquo;{snap.notes}&rdquo;
                  </span>
                )}
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => onSelectDiff(snap.id)}
                  className="rounded border border-neutral-700 px-2 py-0.5 text-neutral-300 transition-colors hover:bg-neutral-800"
                >
                  Diff
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRestore(snap.id)}
                  className="rounded border border-amber-800/80 px-2 py-0.5 text-amber-300 transition-colors hover:bg-amber-950/60 disabled:opacity-50"
                >
                  {restoringId === snap.id ? 'Restoring…' : 'Restore'}
                </button>
              </div>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
