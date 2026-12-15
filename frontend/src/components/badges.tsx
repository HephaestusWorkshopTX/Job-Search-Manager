import type { ApplicationStage, MailSource } from '../types'
import { STAGE_LABELS } from './badge-constants'

const SOURCE_LABELS: Record<string, string> = {
  indeed: 'Indeed',
  linkedin: 'LinkedIn',
  direct: 'Direct',
  other: 'Other',
  gmail: 'Gmail',
  'indeed-alert': 'Indeed alert',
  'linkedin-alert': 'LinkedIn alert',
  ats: 'ATS',
}

export function StageBadge({ stage }: { stage: ApplicationStage }) {
  return (
    <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs font-medium text-neutral-300">
      {STAGE_LABELS[stage]}
    </span>
  )
}

export function SourceBadge({ source, subtle = false }: { source: string; subtle?: boolean }) {
  return (
    <span
      className={
        subtle
          ? 'rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-500'
          : 'rounded-full bg-sky-950 px-2 py-0.5 text-xs font-medium text-sky-300'
      }
    >
      {SOURCE_LABELS[source] ?? source}
    </span>
  )
}

/** Thin lineart external-link arrow — replaces the heavy ↗ glyph. */
export function ExternalLinkIcon({ className = '' }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M7 17 17 7" />
      <path d="M8 7h9v9" />
    </svg>
  )
}

/** Thin lineart trash can — delete/remove/dismiss actions. */
export function TrashIcon({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M2.5 4h11M6.5 4V2.5h3V4M4 4l.7 9.5h6.6L12 4M6.5 6.5v5M9.5 6.5v5" />
    </svg>
  )
}

export { STAGE_LABELS, STAGE_ORDER, STAFFING_STAGE_ORDER } from './badge-constants'
export type { MailSource }
