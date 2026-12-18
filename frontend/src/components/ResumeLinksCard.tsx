import { useEffect, useState } from 'react'
import { api } from '../api'
import type { ResumeLink, UserProfile } from '../types'

interface ResumeLinksCardProps {
  profile: UserProfile | null
  onProfileChange: (p: UserProfile) => void
}

const STATUS_BADGE: Record<ResumeLink['status'], { label: string; cls: string }> = {
  done: {
    label: 'Fetched ✓',
    cls: 'border-emerald-800/70 bg-emerald-950/50 text-emerald-300',
  },
  fetching: {
    label: 'Fetching…',
    cls: 'border-sky-800/70 bg-sky-950/50 text-sky-300 animate-pulse',
  },
  pending: {
    label: 'Pending',
    cls: 'border-neutral-700 bg-neutral-900 text-neutral-400',
  },
  skipped: {
    label: 'Saved only',
    cls: 'border-neutral-700 bg-neutral-900 text-neutral-400',
  },
  error: {
    label: 'Fetch failed',
    cls: 'border-amber-800/70 bg-amber-950/50 text-amber-300',
  },
}

export function ResumeLinksCard({ profile, onProfileChange }: ResumeLinksCardProps) {
  const [busy, setBusy] = useState<'extract' | 'refresh' | 'add' | string | null>(null)
  const [urlDraft, setUrlDraft] = useState('')
  const [labelDraft, setLabelDraft] = useState('')
  const [expandedUrl, setExpandedUrl] = useState<string | null>(null)
  const [editingUrl, setEditingUrl] = useState<string | null>(null)
  const [summaryDraft, setSummaryDraft] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const links = profile?.resume_links ?? []
  const anyFetching = links.some((l) => l.status === 'fetching')

  // Poll while background link extraction/fetching is in flight.
  useEffect(() => {
    if (!anyFetching) return
    const id = setInterval(async () => {
      try {
        const fresh = await api.getProfile()
        if (!fresh) return
        onProfileChange(fresh)
        const stillFetching = (fresh.resume_links ?? []).some(
          (l) => l.status === 'fetching',
        )
        if (!stillFetching) {
          setNotice('Links updated — match scores refreshing')
          void api.scoreListings().catch(() => {})
        }
      } catch {
        // transient poll error — retry next tick
      }
    }, 2000)
    return () => clearInterval(id)
  }, [anyFetching, onProfileChange])

  const scanResume = async (force = false) => {
    setBusy('extract')
    setError(null)
    setNotice(null)
    try {
      const updated = await api.extractProfileLinks(force)
      onProfileChange(updated)
      const count = updated.resume_links?.length ?? 0
      setNotice(
        count > 0
          ? `Found ${count} link${count === 1 ? '' : 's'} — fetching context…`
          : 'No links found in your current resume',
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to extract links')
    } finally {
      setBusy(null)
    }
  }

  const refreshLinks = async (url?: string) => {
    setBusy(url ?? 'refresh')
    setError(null)
    setNotice(null)
    try {
      const updated = await api.refreshProfileLinks(url)
      onProfileChange(updated)
      setNotice(url ? 'Refreshing link…' : 'Refreshing enabled links…')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to refresh links')
    } finally {
      setBusy(null)
    }
  }

  const addLink = async () => {
    const clean = urlDraft.trim()
    if (!clean) return
    setBusy('add')
    setError(null)
    setNotice(null)
    try {
      const updated = await api.addProfileLink(clean, labelDraft.trim() || undefined)
      onProfileChange(updated)
      setUrlDraft('')
      setLabelDraft('')
      setNotice('Link saved — fetching context…')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to add link')
    } finally {
      setBusy(null)
    }
  }

  const toggleLink = async (link: ResumeLink) => {
    setBusy(link.url)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.updateProfileLink({
        url: link.url,
        enabled: !link.enabled,
      })
      onProfileChange(updated)
      setNotice(
        !link.enabled
          ? `Included ${link.label} in matching & writing`
          : `Excluded ${link.label} from matching & writing`,
      )
      void api.scoreListings().catch(() => {})
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update link')
    } finally {
      setBusy(null)
    }
  }

  const saveSummary = async (link: ResumeLink) => {
    setBusy(link.url)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.updateProfileLink({
        url: link.url,
        summary: summaryDraft,
      })
      onProfileChange(updated)
      setEditingUrl(null)
      setNotice(`Saved context notes for ${link.label}`)
      void api.scoreListings().catch(() => {})
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save notes')
    } finally {
      setBusy(null)
    }
  }

  const removeLink = async (link: ResumeLink) => {
    setBusy(link.url)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.deleteProfileLink(link.url)
      onProfileChange(updated)
      if (expandedUrl === link.url) setExpandedUrl(null)
      if (editingUrl === link.url) setEditingUrl(null)
      setNotice(`Removed ${link.label}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove link')
    } finally {
      setBusy(null)
    }
  }

  const activeCount = links.filter((l) => l.enabled && (l.summary?.trim() || '')).length

  return (
    <div className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold">Linked profiles &amp; publications</h3>
            {links.length > 0 && (
              <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-[11px] text-neutral-400">
                {activeCount}/{links.length} feeding context
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-neutral-500">
            Links embedded in your resume (Linktree, publications, portfolio, GitHub) are
            saved here automatically and pulled into match scoring, tailored resumes, and
            cover letters.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void scanResume(false)}
            className="rounded-lg border border-sky-700/80 bg-sky-950/50 px-3 py-1.5 text-xs font-medium text-sky-200 transition-colors hover:bg-sky-900/60 active:bg-sky-900 disabled:opacity-50"
          >
            {busy === 'extract' ? 'Scanning…' : 'Scan resume for links'}
          </button>
          {links.length > 0 && (
            <button
              type="button"
              disabled={busy !== null || anyFetching}
              onClick={() => void refreshLinks()}
              className="rounded-lg border border-neutral-700 bg-neutral-900 px-3 py-1.5 text-xs text-neutral-300 transition-colors hover:bg-neutral-800 active:bg-neutral-700 disabled:opacity-50"
            >
              {busy === 'refresh' || anyFetching ? 'Refreshing…' : 'Refresh all'}
            </button>
          )}
        </div>
      </div>

      {notice && <p className="mt-2 text-xs text-emerald-400">{notice}</p>}
      {error && <p className="mt-2 text-xs text-red-400">{error}</p>}

      {links.length > 0 ? (
        <ul className="mt-3 flex flex-col gap-2">
          {links.map((link) => {
            const badge = STATUS_BADGE[link.status] ?? STATUS_BADGE.pending
            const isExpanded = expandedUrl === link.url
            const isEditing = editingUrl === link.url
            const sublinks = link.sublinks ?? []
            return (
              <li
                key={link.url}
                className="rounded-lg border border-neutral-800 bg-neutral-950/70 p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <a
                        href={link.url}
                        target="_blank"
                        rel="noreferrer"
                        className="truncate text-xs font-medium text-sky-300 hover:underline"
                      >
                        {link.label}
                      </a>
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] ${badge.cls}`}>
                        {badge.label}
                      </span>
                      {sublinks.length > 0 && (
                        <span className="rounded bg-neutral-800 px-1.5 py-0.5 text-[10px] text-neutral-400">
                          {sublinks.length} item{sublinks.length === 1 ? '' : 's'}
                        </span>
                      )}
                      {link.user_edited && (
                        <span className="rounded bg-neutral-800 px-1.5 py-0.5 text-[10px] text-neutral-400">
                          edited
                        </span>
                      )}
                    </div>
                    <p className="mt-0.5 truncate text-[11px] text-neutral-500">
                      {link.url}
                    </p>
                    {link.error && (
                      <p className="mt-1 text-[11px] text-amber-300">{link.error}</p>
                    )}
                    {link.note && !link.summary && (
                      <p className="mt-1 text-[11px] text-neutral-500">{link.note}</p>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <button
                      type="button"
                      role="switch"
                      aria-checked={link.enabled}
                      disabled={busy !== null}
                      onClick={() => void toggleLink(link)}
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] transition-colors ${
                        link.enabled
                          ? 'border-emerald-800/80 bg-emerald-950/40 text-emerald-200 hover:bg-emerald-950/70'
                          : 'border-neutral-700 bg-neutral-900 text-neutral-400 hover:bg-neutral-800'
                      }`}
                    >
                      <span
                        aria-hidden="true"
                        className={`inline-block h-1.5 w-1.5 rounded-full ${
                          link.enabled ? 'bg-emerald-400' : 'bg-neutral-600'
                        }`}
                      />
                      {link.enabled ? 'In context' : 'Excluded'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setExpandedUrl(isExpanded ? null : link.url)}
                      className="rounded border border-neutral-800 px-2 py-1 text-[11px] text-neutral-300 hover:bg-neutral-800"
                    >
                      {isExpanded ? 'Hide context' : 'View / edit'}
                    </button>
                    {link.status !== 'skipped' && (
                      <button
                        type="button"
                        disabled={busy !== null || link.status === 'fetching'}
                        onClick={() => void refreshLinks(link.url)}
                        className="rounded border border-neutral-800 px-2 py-1 text-[11px] text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-40"
                      >
                        Refresh
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => void removeLink(link)}
                      className="rounded border border-neutral-800 px-2 py-1 text-[11px] text-neutral-500 hover:border-red-900 hover:text-red-300 disabled:opacity-40"
                    >
                      Remove
                    </button>
                  </div>
                </div>

                {isExpanded && (
                  <div className="mt-3 flex flex-col gap-2 border-t border-neutral-800/80 pt-3">
                    {isEditing ? (
                      <>
                        <label className="text-[11px] text-neutral-400">
                          Context summary used in scoring, tailored resumes, and cover letters
                        </label>
                        <textarea
                          aria-label={`Context summary for ${link.label}`}
                          rows={5}
                          value={summaryDraft}
                          onChange={(e) => setSummaryDraft(e.target.value)}
                          placeholder="Paste publication titles, project highlights, or portfolio facts…"
                          className="w-full rounded-lg border border-neutral-700 bg-neutral-900 px-3 py-2 text-xs text-neutral-100 focus:border-sky-500 focus:outline-none"
                        />
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void saveSummary(link)}
                            className="rounded-md bg-sky-600 px-3 py-1 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                          >
                            Save notes
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingUrl(null)}
                            className="rounded-md border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:bg-neutral-800"
                          >
                            Cancel
                          </button>
                        </div>
                      </>
                    ) : (
                      <>
                        {link.summary ? (
                          <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-md border border-neutral-800 bg-neutral-900/70 p-2.5 font-sans text-xs leading-relaxed text-neutral-300">
                            {link.summary}
                          </pre>
                        ) : (
                          <p className="text-xs text-neutral-500">
                            No extracted text yet — click Edit notes to add publications or
                            highlights manually.
                          </p>
                        )}
                        {sublinks.length > 0 && (
                          <div className="flex flex-col gap-1">
                            <span className="text-[11px] font-medium text-neutral-400">
                              Discovered items ({sublinks.length})
                            </span>
                            <ul className="flex flex-col gap-1">
                              {sublinks.map((sub) => (
                                <li
                                  key={sub.url}
                                  className="rounded border border-neutral-800/80 bg-neutral-900/50 px-2.5 py-1.5 text-[11px]"
                                >
                                  <a
                                    href={sub.url}
                                    target="_blank"
                                    rel="noreferrer"
                                    className="font-medium text-sky-300 hover:underline"
                                  >
                                    {sub.label || sub.title || sub.url}
                                  </a>
                                  {sub.snippet && (
                                    <p className="mt-0.5 text-neutral-400">{sub.snippet}</p>
                                  )}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                        <div>
                          <button
                            type="button"
                            onClick={() => {
                              setSummaryDraft(link.summary ?? '')
                              setEditingUrl(link.url)
                            }}
                            className="rounded border border-neutral-700 px-2.5 py-1 text-[11px] text-neutral-300 hover:bg-neutral-800"
                          >
                            Edit notes
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="mt-3 text-xs text-neutral-500">
          No links saved yet. Upload a resume or click{' '}
          <span className="text-neutral-300">Scan resume for links</span> to extract
          embedded links automatically.
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-neutral-800/80 pt-3">
        <input
          type="url"
          aria-label="Add link URL"
          value={urlDraft}
          onChange={(e) => setUrlDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              void addLink()
            }
          }}
          placeholder="https://example.org/publications or portfolio URL"
          className="min-w-[220px] flex-1 rounded-lg border border-neutral-800 bg-neutral-950 px-3 py-1.5 text-xs text-neutral-100 placeholder:text-neutral-600 focus:border-sky-500 focus:outline-none"
        />
        <input
          type="text"
          aria-label="Add link label"
          value={labelDraft}
          onChange={(e) => setLabelDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              void addLink()
            }
          }}
          placeholder="Label (optional)"
          className="w-36 rounded-lg border border-neutral-800 bg-neutral-950 px-3 py-1.5 text-xs text-neutral-100 placeholder:text-neutral-600 focus:border-sky-500 focus:outline-none"
        />
        <button
          type="button"
          disabled={busy !== null || !urlDraft.trim()}
          onClick={() => void addLink()}
          className="rounded-lg border border-neutral-700 bg-neutral-800 px-3 py-1.5 text-xs font-medium text-neutral-100 transition-colors hover:bg-neutral-700 disabled:opacity-40"
        >
          {busy === 'add' ? 'Adding…' : 'Add link'}
        </button>
      </div>
    </div>
  )
}
