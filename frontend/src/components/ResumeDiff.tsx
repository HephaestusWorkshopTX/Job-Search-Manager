import { useMemo, useState } from 'react'
import type { ResumeIntegrity } from '../types'
import { diffResumeLines, type DiffRow } from './resume-diff'

interface ResumeDiffProps {
  sourceText: string
  tailoredMarkdown: string
  integrity?: ResumeIntegrity
  pageCount?: number
  emptyLabel?: string
}

export function ResumeDiff({
  sourceText,
  tailoredMarkdown,
  integrity,
  pageCount,
  emptyLabel = 'No content lines differ from the master resume. Switch to Full diff to inspect every line.',
}: ResumeDiffProps) {
  const [changesOnly, setChangesOnly] = useState(false)

  const diff = useMemo(
    () => diffResumeLines(sourceText, tailoredMarkdown),
    [sourceText, tailoredMarkdown],
  )

  const visibleRows = useMemo(
    () => (changesOnly ? diff.rows.filter((r) => r.kind !== 'unchanged') : diff.rows),
    [diff.rows, changesOnly],
  )

  const totalChanges = diff.modified + diff.added + diff.removed

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-neutral-800 bg-neutral-950 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-neutral-800 pb-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-neutral-200">
            {totalChanges === 0 ? 'No text differences detected' : `${totalChanges} change${totalChanges === 1 ? '' : 's'}`}
          </span>
          {diff.modified > 0 && (
            <span className="rounded-full bg-amber-950/80 px-2 py-0.5 text-amber-300">
              {diff.modified} modified
            </span>
          )}
          {diff.added > 0 && (
            <span className="rounded-full bg-emerald-950/80 px-2 py-0.5 text-emerald-300">
              +{diff.added} added
            </span>
          )}
          {diff.removed > 0 && (
            <span className="rounded-full bg-red-950/80 px-2 py-0.5 text-red-300">
              −{diff.removed} removed
            </span>
          )}
          {pageCount != null && (
            <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-neutral-300">
              {pageCount} page{pageCount === 1 ? '' : 's'}
            </span>
          )}
          {integrity && (
            <span
              className={`rounded-full px-2 py-0.5 ${
                integrity.ok
                  ? 'bg-emerald-950/70 text-emerald-300'
                  : 'bg-amber-950/80 text-amber-300'
              }`}
              title={
                integrity.ok
                  ? `Verified ${integrity.matched_entries}/${integrity.source_entries} entries + header`
                  : integrity.missing.map((m) => `${m.entry}: missing ${m.field} (${m.expected})`).join('\n')
              }
            >
              {integrity.ok
                ? '✓ All header & entry metadata preserved'
                : `⚠ ${integrity.missing_count} metadata item${integrity.missing_count === 1 ? '' : 's'} flagged`}
            </span>
          )}
        </div>

        <div className="inline-flex rounded-md border border-neutral-800 bg-neutral-900 p-0.5">
          <button
            type="button"
            onClick={() => setChangesOnly(true)}
            aria-pressed={changesOnly}
            className={`rounded px-2 py-0.5 text-xs transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
              changesOnly
                ? 'bg-neutral-800 font-medium text-neutral-100'
                : 'text-neutral-400 hover:text-neutral-200'
            }`}
          >
            Changes only
          </button>
          <button
            type="button"
            onClick={() => setChangesOnly(false)}
            aria-pressed={!changesOnly}
            className={`rounded px-2 py-0.5 text-xs transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-500 ${
              !changesOnly
                ? 'bg-neutral-800 font-medium text-neutral-100'
                : 'text-neutral-400 hover:text-neutral-200'
            }`}
          >
            Full diff ({diff.rows.length})
          </button>
        </div>
      </div>

      {visibleRows.length === 0 ? (
        <p className="text-xs text-neutral-500">
          {emptyLabel}
        </p>
      ) : (
        <ul className="flex flex-col gap-1.5 text-xs leading-relaxed">
          {visibleRows.map((row, idx) => (
            <DiffRowItem key={idx} row={row} />
          ))}
        </ul>
      )}
    </div>
  )
}

function DiffRowItem({ row }: { row: DiffRow }) {
  if (row.kind === 'unchanged') {
    return (
      <li className="min-w-0 break-words px-2 py-0.5 text-neutral-500">
        {row.after}
      </li>
    )
  }
  if (row.kind === 'added') {
    return (
      <li className="min-w-0 break-words rounded border-l-2 border-emerald-500 bg-emerald-950/35 px-2.5 py-1 text-emerald-200">
        <span className="mr-1.5 select-none font-mono text-emerald-400">+</span>
        {row.after}
      </li>
    )
  }
  if (row.kind === 'removed') {
    return (
      <li className="min-w-0 break-words rounded border-l-2 border-red-500 bg-red-950/35 px-2.5 py-1 text-red-300 line-through decoration-red-500/70">
        <span className="mr-1.5 inline-block select-none font-mono text-red-400 no-underline">−</span>
        {row.before}
      </li>
    )
  }
  return (
    <li className="min-w-0 break-words rounded border-l-2 border-amber-500 bg-neutral-900/90 px-2.5 py-1.5 text-neutral-200">
      <span className="mr-1.5 select-none font-mono text-amber-400">~</span>
      {(row.words ?? []).map((tok, i) =>
        tok.kind === 'removed' ? (
          <del
            key={i}
            className="rounded bg-red-950/80 px-0.5 text-red-300 line-through decoration-red-400/80"
          >
            {tok.text}
          </del>
        ) : tok.kind === 'added' ? (
          <ins
            key={i}
            className="rounded bg-emerald-950/90 px-0.5 text-emerald-200 no-underline"
          >
            {tok.text}
          </ins>
        ) : (
          <span key={i}>{tok.text}</span>
        ),
      )}
    </li>
  )
}
