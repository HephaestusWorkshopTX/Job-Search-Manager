import { useEffect, useState } from 'react'
import { api } from '../api'
import type { JobListing } from '../types'
import { ListingDetail } from './ListingDetail'

export interface DetailRef {
  kind: 'listing' | 'application'
  id: number
}

const NO_LINKED_LISTING =
  'No linked listing — this application came from email or was added manually.'

function DetailError({ message, onClose }: { message: string; onClose: () => void }) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      role="dialog"
      aria-modal="true"
    >
      <div className="w-full max-w-md rounded-xl border border-neutral-700 bg-neutral-900 p-5 shadow-xl">
        <p className="text-sm text-red-400">{message}</p>
        <button
          onClick={onClose}
          className="mt-4 rounded-lg bg-neutral-800 px-3 py-1.5 text-sm text-neutral-200 hover:bg-neutral-700"
        >
          Close
        </button>
      </div>
    </div>
  )
}

/** Resolves a `#listing/{id}` / `#application/{id}` hash ref into the
 *  listing detail modal. Applications resolve through their linked
 *  listing; unlinked ones surface a friendly error instead of a dead end. */
export function DetailHost({
  detail,
  onClose,
  onChanged,
}: {
  detail: DetailRef
  onClose: () => void
  onChanged?: () => void
}) {
  const [listing, setListing] = useState<JobListing | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setListing(null)
    setError(null)
    const request =
      detail.kind === 'listing'
        ? api.getListing(detail.id)
        : api.applicationListing(detail.id)
    request
      .then((l) => {
        if (!cancelled) setListing(l)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        const msg = err instanceof Error ? err.message : 'Failed to load listing'
        setError(
          detail.kind === 'application' && msg.includes('404')
            ? NO_LINKED_LISTING
            : msg,
        )
      })
    return () => {
      cancelled = true
    }
  }, [detail])

  if (error) return <DetailError message={error} onClose={onClose} />
  if (!listing) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
        <p className="text-sm text-neutral-400">Loading listing…</p>
      </div>
    )
  }
  return <ListingDetail listing={listing} onClose={onClose} onChanged={onChanged} />
}
