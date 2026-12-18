import { useState, type ReactNode } from 'react'
import type { JobListing } from '../types'

export type StepTabId = 'report' | 'resume' | 'cover'

interface JobOverviewPanelProps {
  listing: JobListing
  scorePanel: ReactNode
  onSelectTab: (tab: StepTabId) => void
}

type StepStatus = 'done' | 'review' | 'running' | 'idle'

interface StepCard {
  id: StepTabId
  step: string
  title: string
  status: StepStatus
  detail: string
}

const PREVIEW_CHAR_THRESHOLD = 320
const PREVIEW_LINE_THRESHOLD = 5

function cardClasses(status: StepStatus): string {
  if (status === 'done') {
    return 'border-emerald-700/80 bg-emerald-950/35 text-emerald-100 hover:border-emerald-500 hover:bg-emerald-950/55'
  }
  if (status === 'review') {
    return 'border-amber-700/80 bg-amber-950/30 text-amber-100 hover:border-amber-500 hover:bg-amber-950/50'
  }
  if (status === 'running') {
    return 'border-sky-700/80 bg-sky-950/30 text-sky-100 hover:border-sky-500'
  }
  return 'border-neutral-800 bg-neutral-950/70 text-neutral-200 hover:border-neutral-700 hover:bg-neutral-900'
}

function statusPill(status: StepStatus): { label: string; cls: string } {
  if (status === 'done') {
    return { label: '✓ Complete', cls: 'bg-emerald-900/70 text-emerald-200' }
  }
  if (status === 'review') {
    return { label: 'Needs review', cls: 'bg-amber-900/70 text-amber-200' }
  }
  if (status === 'running') {
    return { label: 'Running…', cls: 'bg-sky-900/70 text-sky-200' }
  }
  return { label: 'Not started', cls: 'bg-neutral-800 text-neutral-400' }
}

export function JobOverviewPanel({
  listing,
  scorePanel,
  onSelectTab,
}: JobOverviewPanelProps) {
  const [expanded, setExpanded] = useState(false)

  const analysis = listing.match_analysis
  const tailored = listing.tailored_resume
  const coverLetter = listing.cover_letter

  const reportStatus: StepStatus =
    analysis?.status === 'done'
      ? 'done'
      : analysis?.status === 'running'
        ? 'running'
        : 'idle'

  const resumeStatus: StepStatus =
    tailored?.status === 'done'
      ? 'done'
      : tailored?.status === 'review'
        ? 'review'
        : tailored?.status === 'running'
          ? 'running'
          : 'idle'

  const coverStatus: StepStatus =
    coverLetter?.status === 'done'
      ? 'done'
      : coverLetter?.status === 'running' ||
          coverLetter?.review?.status === 'running' ||
          coverLetter?.revising?.status === 'running'
        ? 'running'
        : 'idle'

  const steps: StepCard[] = [
    {
      id: 'report',
      step: 'Step 1',
      title: 'Skill match report',
      status: reportStatus,
      detail:
        analysis?.status === 'done'
          ? analysis.fit_score != null
            ? `Fit score ${analysis.fit_score}/100`
            : 'Requirements analyzed'
          : analysis?.status === 'running'
            ? 'Analyzing posting…'
            : 'Compare requirements vs resume',
    },
    {
      id: 'resume',
      step: 'Step 2',
      title: 'Tailored resume',
      status: resumeStatus,
      detail:
        tailored?.status === 'done'
          ? tailored.page_count != null
            ? `${tailored.page_count} page${tailored.page_count === 1 ? '' : 's'} ready`
            : 'Ready for PDF / .docx'
          : tailored?.status === 'review'
            ? 'Review proposed edits'
            : tailored?.status === 'running'
              ? 'Generating resume…'
              : 'Plan & apply surgical edits',
    },
    {
      id: 'cover',
      step: 'Step 3',
      title: 'Cover letter',
      status: coverStatus,
      detail:
        coverLetter?.status === 'done'
          ? coverLetter.word_count != null
            ? `${coverLetter.word_count} words ready`
            : 'Ready for PDF / .docx'
          : coverStatus === 'running'
            ? 'Drafting / updating…'
            : 'Write in your voice',
    },
  ]

  const description = listing.description?.trim() ?? ''
  const lineCount = description ? description.split(/\n/).length : 0
  const canCollapse =
    description.length > PREVIEW_CHAR_THRESHOLD || lineCount > PREVIEW_LINE_THRESHOLD

  const metaFacts = [
    listing.location,
    listing.salary_text,
    listing.seniority,
    `Source: ${listing.source}`,
  ].filter(Boolean) as string[]

  return (
    <div className="mt-4 flex flex-col gap-4">
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        {steps.map((s) => {
          const pill = statusPill(s.status)
          return (
            <button
              key={s.id}
              type="button"
              onClick={() => onSelectTab(s.id)}
              className={`flex flex-col gap-1.5 rounded-lg border p-3 text-left transition-colors focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400 ${cardClasses(s.status)}`}
            >
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="uppercase tracking-wide opacity-70">{s.step}</span>
                <span className={`rounded-full px-2 py-0.5 font-medium ${pill.cls}`}>
                  {pill.label}
                </span>
              </div>
              <div className="text-sm font-semibold">{s.title}</div>
              <div className="text-xs opacity-75">{s.detail}</div>
            </button>
          )
        })}
      </div>

      {metaFacts.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-300">
          {metaFacts.map((fact) => (
            <span
              key={fact}
              className="rounded-full border border-neutral-800 bg-neutral-950 px-2.5 py-0.5"
            >
              {fact}
            </span>
          ))}
        </div>
      )}

      {scorePanel}

      <section className="flex flex-col gap-2 rounded-lg border border-neutral-800 bg-neutral-950 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-neutral-400">
            Job description
          </h3>
          {canCollapse && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="rounded border border-neutral-700 px-2.5 py-1 text-xs font-medium text-sky-300 transition-colors hover:bg-neutral-800 active:bg-neutral-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-sky-400"
            >
              {expanded ? 'Show less' : 'Expand description'}
            </button>
          )}
        </div>

        {description ? (
          <div className="relative">
            <div
              className={`whitespace-pre-line text-sm leading-relaxed text-neutral-300 ${
                canCollapse && !expanded ? 'line-clamp-5 overflow-hidden' : ''
              }`}
            >
              {description}
            </div>
            {canCollapse && !expanded && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-neutral-950 to-transparent"
              />
            )}
          </div>
        ) : (
          <p className="text-sm text-neutral-500">
            No job description was captured for this listing.
          </p>
        )}

        {canCollapse && (
          <div className="flex justify-start pt-1">
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="text-xs font-medium text-sky-400 transition-colors hover:text-sky-300"
            >
              {expanded ? 'Collapse description ↑' : 'Read full job description ↓'}
            </button>
          </div>
        )}
      </section>
    </div>
  )
}
