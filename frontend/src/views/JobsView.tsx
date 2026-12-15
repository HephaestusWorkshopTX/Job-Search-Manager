import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { JobListing, ListingStatus } from '../types'
import { ExternalLinkIcon, SourceBadge, TrashIcon } from '../components/badges'
import { LocationMeta, SalaryStat, ScoreStat } from '../components/jobcard'
import { CARD_CLASS, LEVEL_LABELS, timeAgo } from '../components/jobcard-utils'

const STATUS_FILTERS: { id: ListingStatus | 'all'; label: string }[] = [
  { id: 'new', label: 'New' },
  { id: 'saved', label: 'Saved' },
  { id: 'dismissed', label: 'Dismissed' },
  { id: 'filtered', label: 'Filtered' },
  { id: 'all', label: 'All' },
]

export function JobsView({ refreshSignal = 0 }: { refreshSignal?: number }) {
  const [listings, setListings] = useState<JobListing[]>([])
  const [status, setStatus] = useState<ListingStatus | 'all'>('new')
  const [loading, setLoading] = useState(true)
  const [polling, setPolling] = useState(false)
  const [scoring, setScoring] = useState(false)
  const [enriching, setEnriching] = useState<{ done: number; total: number } | null>(null)
  const [pendingId, setPendingId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const load = useCallback(async () => {
    setListings(await api.listListings(status === 'all' ? {} : { status }))
  }, [status])

  useEffect(() => {
    let cancelled = false
    api
      .listListings(status === 'all' ? {} : { status })
      .then((rows) => {
        if (!cancelled) setListings(rows)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load listings')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [status])

  // Bumped by App when a listing-detail modal reports a change (save,
  // dismiss, analysis) so the cards reflect it without a manual reload.
  const prevRefresh = useRef(refreshSignal)
  useEffect(() => {
    if (refreshSignal === prevRefresh.current) return
    prevRefresh.current = refreshSignal
    void load()
  }, [refreshSignal, load])

  const poll = async () => {
    setPolling(true)
    setError(null)
    setNotice(null)
    try {
      const stats = await api.pollListings()
      setNotice(
        `Polled ${stats.orgs} orgs: ${stats.fetched} fetched, ${stats.new} new` +
          (stats.errors.length ? ` (${stats.errors.length} errors)` : ''),
      )
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Poll failed')
    } finally {
      setPolling(false)
    }
  }

  const rescore = async (force = false) => {
    setScoring(true)
    setError(null)
    try {
      const result = await api.scoreListings(force)
      const linked =
        result.applications_linked
          ? ` · linked ${result.applications_linked} tracked job${
              result.applications_linked === 1 ? '' : 's'
            }`
          : ''
      setNotice(
        result.stale === 0
          ? `All preliminary matches current — nothing to update${linked}`
          : `Updated ${result.scored} of ${result.total} preliminary matches (${result.method ?? 'semantic'})${linked}`,
      )
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scoring failed')
    } finally {
      setScoring(false)
    }
  }

  // Poll enrich progress while a backfill is running.
  useEffect(() => {
    if (!enriching) return
    const timer = setInterval(async () => {
      try {
        const s = await api.enrichStatus()
        setEnriching({ done: s.done, total: s.total })
        if (!s.running) {
          setEnriching(null)
          setNotice(`Enriched ${s.done} listings`)
          await load()
        }
      } catch {
        setEnriching(null)
      }
    }, 3000)
    return () => clearInterval(timer)
  }, [enriching !== null]) // eslint-disable-line react-hooks/exhaustive-deps

  const enrich = async () => {
    setError(null)
    try {
      const result = await api.enrichListings()
      if (result.started) setEnriching({ done: 0, total: 0 })
      else setNotice('Enrichment already running')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Enrich failed')
    }
  }

  const act = async (
    id: number,
    action: 'save' | 'dismiss' | 'restore' | 'unsave',
  ) => {
    setPendingId(id)
    setError(null)
    setNotice(null)
    try {
      if (action === 'save') {
        await api.saveListing(id)
        setNotice('Saved to Tracked pipeline')
      } else if (action === 'dismiss') {
        await api.dismissListing(id)
        setNotice('Dismissed')
      } else if (action === 'unsave') {
        await api.unsaveListing(id)
        setNotice('Removed from pipeline')
      } else {
        await api.restoreListing(id)
        setNotice('Restored to new listings')
      }
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : `${action} failed`)
    } finally {
      setPendingId(null)
    }
  }

  return (
    <div className="flex flex-col gap-4 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Discover</h2>
        <div className="flex items-center gap-2">
          <button
            onClick={() => void rescore()}
            disabled={scoring}
            title="Recompute preliminary matches that are stale or missing — includes tracked jobs; no LLM involved"
            className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
          >
            {scoring ? 'Scoring…' : 'Update scores'}
          </button>
          <button
            onClick={() => void rescore(true)}
            disabled={scoring}
            title="Force-recompute every preliminary match from scratch — reuses cached embeddings; includes tracked jobs"
            className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-400 hover:bg-neutral-800 disabled:opacity-50"
          >
            Recompute all
          </button>
          <button
            onClick={() => void enrich()}
            disabled={enriching !== null}
            className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
          >
            {enriching ? `Enriching ${enriching.done}/${enriching.total}…` : 'Fetch descriptions'}
          </button>
          <button
            onClick={() => void poll()}
            disabled={polling}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
          >
            {polling ? 'Polling…' : 'Poll career sites'}
          </button>
        </div>
      </div>

      <div className="flex gap-1">
        {STATUS_FILTERS.map((f) => (
          <button
            key={f.id}
            onClick={() => setStatus(f.id)}
            className={`rounded-full px-3 py-1 text-xs font-medium ${
              status === f.id
                ? 'bg-sky-600 text-white'
                : 'bg-neutral-800 text-neutral-400 hover:bg-neutral-700'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      <p className="text-xs text-neutral-500">
        <span className="font-medium text-neutral-400">Preliminary match</span> is the
        fast blended estimate on each card — updated by the buttons above.
        A <span className="font-medium text-neutral-400">match report</span> is a
        deeper LLM analysis of requirements vs your resume, run per job from
        the title or the pipeline.
      </p>

      {notice && <p className="text-sm text-emerald-400">{notice}</p>}
      {error && <p className="text-sm text-red-400">{error}</p>}
      {loading && listings.length === 0 && (
        <p className="text-neutral-400">Loading listings…</p>
      )}
      {!loading && !error && listings.length === 0 && (
        <div className="rounded-xl border border-dashed border-neutral-800 p-8 text-center text-neutral-400">
          <p>No {status === 'all' ? '' : `${status} `}listings{status === 'new' ? ' — check back after the next poll' : ''}.</p>
          <p className="mt-1 text-xs">
            Add a careers URL to a tracked org in Profile, then hit “Poll career sites”.
          </p>
        </div>
      )}

      <ul
        className={`flex flex-col gap-2 transition-opacity ${
          loading ? 'opacity-50' : ''
        }`}
        aria-busy={loading}
      >
        {listings.map((listing) => (
          <ListingRow
            key={listing.id}
            listing={listing}
            pending={pendingId === listing.id}
            onSave={() => void act(listing.id, 'save')}
            onDismiss={() => void act(listing.id, 'dismiss')}
            onRestore={() => void act(listing.id, 'restore')}
            onUnsave={() => void act(listing.id, 'unsave')}
          />
        ))}
      </ul>
    </div>
  )
}

function ListingRow({
  listing,
  pending,
  onSave,
  onDismiss,
  onRestore,
  onUnsave,
}: {
  listing: JobListing
  pending: boolean
  onSave: () => void
  onDismiss: () => void
  onRestore: () => void
  onUnsave: () => void
}) {
  return (
    <li className={CARD_CLASS}>
      <div className="flex items-baseline gap-2">
        <span className="text-base font-semibold text-neutral-100">{listing.company}</span>
        <SourceBadge source={listing.source} subtle />
        {listing.seniority && (
          <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-400">
            {LEVEL_LABELS[listing.seniority] ?? listing.seniority}
          </span>
        )}
        <span className="ml-auto text-xs text-neutral-500">seen {timeAgo(listing.last_seen_at)}</span>
      </div>
      <a
        href={`#listing/${listing.id}`}
        title="View listing details"
        className="mt-1 block text-sm font-medium text-sky-300 hover:text-sky-200"
      >
        {listing.title}
      </a>
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1.5">
        {listing.match_score != null && <ScoreStat score={listing.match_score} />}
        <SalaryStat listing={listing} />
        {listing.status !== 'new' && (
          <span className="text-xs text-neutral-500">— {listing.status}</span>
        )}
      </div>
      <div className="mt-1.5">
        <LocationMeta location={listing.location} />
      </div>

      {listing.description && (
        <details className="mt-2">
          <summary className="cursor-pointer text-xs text-neutral-500 hover:text-neutral-300">
            job description
          </summary>
          <p className="mt-2 max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-neutral-950 p-3 text-xs leading-relaxed text-neutral-300">
            {listing.description}
          </p>
        </details>
      )}

      <div className="mt-3 flex items-center gap-2">
        <a
          href={listing.url}
          target="_blank"
          rel="noreferrer"
          title="Apply on the employer's site"
          className="inline-flex items-center gap-1 rounded-lg border border-emerald-800 px-3 py-1 text-xs font-medium text-emerald-300 hover:bg-emerald-950"
        >
          Apply <ExternalLinkIcon className="h-[1em] w-[1em]" />
        </a>
        <button
          onClick={listing.status === 'saved' ? onUnsave : onSave}
          disabled={pending || (listing.status !== 'saved' && listing.already_in_pipeline)}
          title={
            listing.status === 'saved'
              ? 'In pipeline — click to remove'
              : listing.already_in_pipeline
                ? 'Already in pipeline via another listing'
                : 'Save to pipeline'
          }
          className={`rounded-lg px-3 py-1 text-xs font-medium disabled:opacity-50 ${
            listing.status === 'saved' || listing.already_in_pipeline
              ? 'border border-emerald-800 text-emerald-400 hover:bg-emerald-950'
              : 'bg-emerald-700 hover:bg-emerald-600'
          }`}
        >
          {listing.status === 'saved' || listing.already_in_pipeline
            ? pending
              ? 'Removing…'
              : 'In pipeline ✓'
            : 'Save to pipeline'}
        </button>
        {listing.status === 'new' && (
          <button
            onClick={onDismiss}
            disabled={pending}
            aria-label="Dismiss listing"
            title={pending ? 'Dismissing…' : 'Dismiss'}
            className="rounded-lg px-2 py-1 text-neutral-400 hover:bg-neutral-800 hover:text-red-400 disabled:opacity-50"
          >
            <TrashIcon />
          </button>
        )}
        {(listing.status === 'filtered' || listing.status === 'dismissed') && (
          <button
            onClick={onRestore}
            disabled={pending}
            className="rounded-lg px-3 py-1 text-xs text-neutral-400 hover:bg-neutral-800 hover:text-sky-300 disabled:opacity-50"
          >
            Restore
          </button>
        )}
      </div>
    </li>
  )
}
