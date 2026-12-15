import type { JobListing } from '../types'
import { formatSalary, locationType, scoreStyle, type LocationType } from './jobcard-utils'

/** Shared card metric displays so Discover, Tracked, and Staffing
 * cards read as one design system. */

const TYPE_BADGE: Record<LocationType, string> = {
  remote: 'bg-sky-950 text-sky-300',
  hybrid: 'bg-amber-950 text-amber-300',
  onsite: 'bg-neutral-800 text-neutral-400',
}

const TYPE_LABEL: Record<LocationType, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'On-site',
}

/** Location on its own line — text left, work-mode badge right. */
export function LocationMeta({ location }: { location: string | null | undefined }) {
  const type = locationType(location)
  return (
    <div className="flex items-center justify-between gap-3 text-sm text-neutral-300">
      <span>{location ?? 'Location not listed'}</span>
      {type && (
        <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${TYPE_BADGE[type]}`}>
          {TYPE_LABEL[type]}
        </span>
      )}
    </div>
  )
}

/** Preliminary match — the fast blended estimate (semantic + keywords +
 *  role domain, adjusted by fit flags). Shown until a match report runs. */
export function ScoreStat({ score }: { score: number }) {
  return (
    <span
      className={`text-lg font-bold leading-none ${scoreStyle(score)}`}
      title="Preliminary match — fast blended estimate, not the LLM match report."
    >
      {score}%
      <span className="ml-1 text-xs font-normal text-neutral-500">prelim match</span>
    </span>
  )
}

/** Match report score — the LLM report's holistic fit judgment, shown
 *  next to the preliminary estimate so both are visible. */
export function ReportScoreStat({ score }: { score: number }) {
  return (
    <span
      className={`text-lg font-bold leading-none ${scoreStyle(score)}`}
      title="Match report — the LLM report's holistic fit judgment (requirements vs your resume)"
    >
      {score}%
      <span className="ml-1 text-xs font-normal text-neutral-500">match report</span>
    </span>
  )
}

/** Salary readout — shown only when a range was parsed. */
export function SalaryStat({ listing }: { listing: JobListing }) {
  const salary = formatSalary(listing)
  if (!salary) return null
  return (
    <span className="text-base font-semibold text-emerald-300">{salary}</span>
  )
}
