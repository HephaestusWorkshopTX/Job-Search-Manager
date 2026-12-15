import { useState } from 'react'
import { api, type ApplicationInput } from '../api'
import type { Application, ApplicationKind, ApplicationStage, JobListing } from '../types'
import { SourceBadge, ExternalLinkIcon } from '../components/badges'
import { STAGE_LABELS, STAGE_ORDER, STAFFING_STAGE_ORDER } from '../components/badge-constants'
import { LocationMeta, ReportScoreStat, ScoreStat } from '../components/jobcard'
import { CARD_CLASS, timeAgo } from '../components/jobcard-utils'
import { MatchReport } from '../components/MatchReport'
import { ListingDetail } from '../components/ListingDetail'
import { resumeArtifactStale, useResumeFingerprint } from '../hooks/useResumeFingerprint'

// Board columns group stages: screening is the first interview step, so
// screen+interview share one column. Offer and closed stages collapse
// into a drawer at the bottom — offers are rare enough to not earn a
// column of their own.
interface StageColumn {
  label: string
  stages: ApplicationStage[]
}

const JOB_COLUMNS: StageColumn[] = [
  { label: 'Saved', stages: ['saved'] },
  { label: 'Applied', stages: ['applied'] },
  { label: 'Interviews', stages: ['screen', 'interview'] },
]

// Staffing engagements don't "apply" — an engaged agency relationship is
// Active. Same board otherwise.
const STAFFING_COLUMNS: StageColumn[] = [
  { label: 'Saved', stages: ['saved'] },
  { label: 'Active', stages: ['active'] },
  { label: 'Interviews', stages: ['screen', 'interview'] },
]

interface PipelineViewProps {
  applications: Application[]
  loading: boolean
  error: string | null
  onStageChange: (id: number, stage: ApplicationStage) => Promise<void>
  onDelete: (id: number) => Promise<void>
  onCreate: (input: ApplicationInput) => Promise<void>
  /** Called after a match analysis settles so cards refresh. */
  onChanged?: () => Promise<void>
  /** Restrict the board to one pipeline kind (job applications vs staffing
   * agency engagements). When set, new entries are created with this kind. */
  kind?: ApplicationKind
  title?: string
  addLabel?: string
}

export function PipelineView({
  applications,
  loading,
  error,
  onStageChange,
  onDelete,
  onCreate,
  onChanged,
  kind,
  title = 'Tracked',
  addLabel = 'Track application',
}: PipelineViewProps) {
  const visible = kind ? applications.filter((a) => a.kind === kind) : applications
  const stageOrder = kind === 'staffing' ? STAFFING_STAGE_ORDER : STAGE_ORDER
  const columns = kind === 'staffing' ? STAFFING_COLUMNS : JOB_COLUMNS
  const topStageSet = new Set(columns.flatMap((c) => c.stages))
  const bottomStages = stageOrder.filter((s) => !topStageSet.has(s))
  const bottomCount = bottomStages.reduce(
    (n, s) => n + visible.filter((a) => a.stage === s).length,
    0,
  )
  const [pendingId, setPendingId] = useState<number | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [matchApp, setMatchApp] = useState<Application | null>(null)
  const [detailListing, setDetailListing] = useState<JobListing | null>(null)
  const resumeFp = useResumeFingerprint()

  const openMatch = async (app: Application) => {
    setActionError(null)
    const status = app.match_analysis?.status
    if (!app.match_analysis || status === 'error') {
      try {
        setMatchApp(await api.analyzeApplication(app.id))
        return
      } catch (err) {
        setActionError(err instanceof Error ? err.message : 'Match report failed to start')
        return
      }
    }
    setMatchApp(app)
  }

  const openDetails = async (app: Application) => {
    setActionError(null)
    try {
      setDetailListing(await api.applicationListing(app.id))
    } catch (err) {
      setActionError(
        err instanceof Error && err.message.includes('404')
          ? 'No linked listing — this application came from email or was added manually.'
          : err instanceof Error
            ? err.message
            : 'Failed to load listing',
      )
    }
  }

  const run = async (id: number, action: () => Promise<void>) => {
    setPendingId(id)
    setActionError(null)
    try {
      await action()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Action failed')
    } finally {
      setPendingId(null)
    }
  }

  const submitCreate = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setActionError(null)
    try {
      await onCreate({
        company: String(form.get('company') ?? ''),
        role: String(form.get('role') ?? ''),
        source: String(form.get('source') ?? 'other'),
        kind: kind ?? (String(form.get('kind') ?? 'job') as ApplicationKind),
        url: String(form.get('url') ?? '') || null,
      })
      setShowForm(false)
      event.currentTarget.reset()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to create')
    }
  }

  if (loading) return <p className="p-6 text-neutral-400">Loading pipeline…</p>
  if (error) return <p className="p-6 text-red-400">{error}</p>

  return (
    <div className="flex flex-col gap-4 p-6">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button
          onClick={() => setShowForm((v) => !v)}
          className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 focus-visible:outline-2 focus-visible:outline-sky-400"
        >
          {showForm ? 'Cancel' : addLabel}
        </button>
      </div>

      {actionError && <p className="text-sm text-red-400">{actionError}</p>}

      {showForm && (
        <form onSubmit={submitCreate} className="grid grid-cols-2 gap-3 rounded-xl border border-neutral-800 p-4 md:grid-cols-4">
          <input name="company" required placeholder="Company" className="rounded-lg bg-neutral-900 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-sky-500" />
          <input name="role" required placeholder="Role" className="rounded-lg bg-neutral-900 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-sky-500" />
          <select name="source" className="rounded-lg bg-neutral-900 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-sky-500">
            <option value="indeed">Indeed</option>
            <option value="linkedin">LinkedIn</option>
            <option value="direct">Direct</option>
            <option value="other">Other</option>
          </select>
          {!kind && (
            <select name="kind" className="rounded-lg bg-neutral-900 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-sky-500">
              <option value="job">Job application</option>
              <option value="staffing">Staffing agency</option>
            </select>
          )}
          <input name="url" placeholder="Posting URL" className="rounded-lg bg-neutral-900 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-sky-500" />
          <button type="submit" className="col-span-2 rounded-lg bg-sky-600 px-3 py-2 text-sm font-medium hover:bg-sky-500 md:col-span-4">
            Add to pipeline
          </button>
        </form>
      )}

      {visible.length === 0 && !showForm && (
        <p className="text-neutral-400">
          {kind === 'staffing'
            ? 'No agency engagements yet — add one above when a recruiter or staffing firm reaches out.'
            : 'No applications yet — track your first one above.'}
        </p>
      )}

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {columns.map(renderColumn)}
      </div>

      {bottomCount > 0 && (
        <details className="rounded-xl border border-neutral-800 bg-neutral-900/30">
          <summary className="cursor-pointer px-4 py-3 text-sm text-neutral-400 hover:text-neutral-200">
            {bottomStages.map((s) => STAGE_LABELS[s]).join(' · ')}
            <span className="ml-2 text-xs text-neutral-500">({bottomCount})</span>
          </summary>
          <div className="grid gap-4 border-t border-neutral-800 p-3 md:grid-cols-2 xl:grid-cols-3">
            {bottomStages.map((s) =>
              renderColumn({ label: STAGE_LABELS[s], stages: [s] }),
            )}
          </div>
        </details>
      )}

      {matchApp && (
        <MatchReport
          app={matchApp}
          onClose={() => setMatchApp(null)}
          onChanged={() => void onChanged?.()}
        />
      )}

      {detailListing && (
        <ListingDetail
          listing={detailListing}
          onClose={() => setDetailListing(null)}
          onChanged={() => void onChanged?.()}
        />
      )}
    </div>
  )

  function renderColumn(column: StageColumn) {
          // Best resume match first; unscored cards sink to the bottom,
          // ties break on most recently updated.
          const items = visible
            .filter((a) => column.stages.includes(a.stage))
            .sort(
              (a, b) =>
                (b.match_score ?? -1) - (a.match_score ?? -1) ||
                b.updated_at.localeCompare(a.updated_at),
            )
          return (
            <section key={column.label} className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-3">
              <header className="mb-3 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-neutral-300">{column.label}</h3>
                <span className="text-xs text-neutral-500">{items.length}</span>
              </header>
              <ul className="flex flex-col gap-2">
                {items.map((app) => {
                  // Unified card chrome with Discover: company/agency leads,
                  // role is the link line, location+work-mode in the meta row.
                  const isStaffing = app.kind === 'staffing'
                  const roleLabel = isStaffing && app.role === 'Staffing' ? 'Agency engagement' : app.role
                  const matchStatus = app.match_analysis?.status
                  const reportStale =
                    matchStatus === 'done' &&
                    resumeArtifactStale(app.match_analysis?.resume_fingerprint, resumeFp)
                  return (
                  <li key={app.id} className={CARD_CLASS}>
                    <div className="flex items-baseline gap-2">
                      <span className="text-base font-semibold text-neutral-100">{app.company}</span>
                      {isStaffing && (
                        <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-500">
                          staffing
                        </span>
                      )}
                      <SourceBadge source={app.source} subtle />
                      <span className="ml-auto text-xs text-neutral-500">added {timeAgo(app.created_at)}</span>
                    </div>
                    {app.url ? (
                      <a
                        href={app.url}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-1 block text-sm font-medium text-sky-300 hover:text-sky-200"
                      >
                        {roleLabel} <ExternalLinkIcon className="ml-0.5 inline h-[1em] w-[1em] align-[-0.15em]" />
                      </a>
                    ) : (
                      <p className="mt-1 text-sm font-medium text-neutral-200">{roleLabel}</p>
                    )}
                    <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1.5">
                      {app.match_score != null && <ScoreStat score={app.match_score} />}
                      {matchStatus === 'done' &&
                        app.match_analysis?.fit_score != null && (
                          <ReportScoreStat score={app.match_analysis.fit_score} />
                        )}
                      <LocationMeta location={app.location} />
                      {matchStatus === 'done' && (
                        <span
                          className={
                            reportStale ? 'text-xs text-amber-400' : 'text-xs text-emerald-400'
                          }
                          title={
                            reportStale
                              ? 'Resume changed since this report — open and re-run'
                              : undefined
                          }
                        >
                          {reportStale ? 'resume changed — re-run' : 'match report ready'}
                        </span>
                      )}
                      {matchStatus === 'running' && (
                        <span className="text-xs text-amber-400">report running…</span>
                      )}
                    </div>
                    <div className="mt-3 flex items-center gap-2">
                      <select
                        value={app.stage}
                        disabled={pendingId === app.id}
                        onChange={(e) => void run(app.id, () => onStageChange(app.id, e.target.value as ApplicationStage))}
                        className="min-w-0 flex-1 rounded-md bg-neutral-900 px-2 py-1 text-xs outline-none focus:ring-1 focus:ring-sky-500 disabled:opacity-50"
                      >
                        {stageOrder.map((s) => (
                          <option key={s} value={s}>{STAGE_LABELS[s]}</option>
                        ))}
                      </select>
                      <button
                        onClick={() => void openMatch(app)}
                        title={matchStatus === 'done' ? 'View match report' : 'Run match report'}
                        className="rounded-md px-2 py-1 text-xs text-sky-400 hover:bg-sky-950 disabled:opacity-50"
                      >
                        {matchStatus === 'done' ? 'Report' : 'Match'}
                      </button>
                      <button
                        onClick={() => void openDetails(app)}
                        title="View listing detail, match breakdown, and tailored resume"
                        className="rounded-md px-2 py-1 text-xs text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
                      >
                        Details
                      </button>
                      <button
                        disabled={pendingId === app.id}
                        onClick={() => void run(app.id, () => onDelete(app.id))}
                        className="rounded-md px-2 py-1 text-xs text-red-400 hover:bg-red-950 disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </div>
                  </li>
                  )
                })}
              </ul>
            </section>
          )
  }
}
