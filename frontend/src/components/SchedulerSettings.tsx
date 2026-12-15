import { useEffect, useState } from 'react'
import { api } from '../api'
import type { SchedulerSettings as SchedulerSettingsData } from '../types'

export function SchedulerSettings() {
  const [saved, setSaved] = useState<SchedulerSettingsData | null>(null)
  const [gmailEnabled, setGmailEnabled] = useState(true)
  const [gmailMinutes, setGmailMinutes] = useState('15')
  const [jobsEnabled, setJobsEnabled] = useState(true)
  const [jobsHours, setJobsHours] = useState('6')
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const syncForm = (s: SchedulerSettingsData) => {
    setSaved(s)
    setGmailEnabled(s.gmail_sync_enabled)
    setGmailMinutes(String(s.gmail_sync_interval_minutes))
    setJobsEnabled(s.job_sources_enabled)
    setJobsHours(String(s.job_sources_interval_hours))
  }

  useEffect(() => {
    api.getSchedulerSettings().then(syncForm).catch(() => {})
  }, [])

  const dirty =
    saved !== null &&
    (gmailEnabled !== saved.gmail_sync_enabled ||
      Number(gmailMinutes) !== saved.gmail_sync_interval_minutes ||
      jobsEnabled !== saved.job_sources_enabled ||
      Number(jobsHours) !== saved.job_sources_interval_hours)

  const save = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.saveSchedulerSettings({
        gmail_sync_enabled: gmailEnabled,
        gmail_sync_interval_minutes: Math.max(1, Math.round(Number(gmailMinutes) || 15)),
        job_sources_enabled: jobsEnabled,
        job_sources_interval_hours: Math.max(0.25, Number(jobsHours) || 6),
      })
      syncForm(updated)
      setNotice('Scheduler updated (applied immediately)')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save scheduler settings')
    } finally {
      setPending(false)
    }
  }

  const reset = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      const updated = await api.resetSchedulerSettings()
      syncForm(updated)
      setNotice('Reverted to .env scheduler defaults')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reset scheduler settings')
    } finally {
      setPending(false)
    }
  }

  if (!saved) {
    return <p className="text-sm text-neutral-500">Loading scheduler settings…</p>
  }

  return (
    <div className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-4">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-semibold">Background sync & polling</h3>
        <span
          className={`rounded-full px-2 py-0.5 text-xs ${
            saved.source === 'custom'
              ? 'bg-sky-950 text-sky-300'
              : 'bg-neutral-800 text-neutral-400'
          }`}
        >
          {saved.source === 'custom' ? 'custom' : 'from .env'}
        </span>
      </div>
      <p className="mt-1 text-xs text-neutral-500">
        Changes take effect immediately without restarting the server.
      </p>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-2 rounded-lg border border-neutral-800 bg-neutral-950 p-3">
          <label className="flex items-center gap-2 text-sm text-neutral-200">
            <input
              type="checkbox"
              checked={gmailEnabled}
              onChange={(e) => setGmailEnabled(e.target.checked)}
              className="accent-sky-500"
            />
            Gmail background sync
          </label>
          <label className="flex items-center gap-2 text-xs text-neutral-400">
            Every
            <input
              type="number"
              min={1}
              max={1440}
              value={gmailMinutes}
              onChange={(e) => setGmailMinutes(e.target.value)}
              className="w-20 rounded-md bg-neutral-900 px-2 py-1 text-sm text-neutral-100 outline-none focus:ring-1 focus:ring-sky-500"
            />
            minutes
          </label>
        </div>

        <div className="flex flex-col gap-2 rounded-lg border border-neutral-800 bg-neutral-950 p-3">
          <label className="flex items-center gap-2 text-sm text-neutral-200">
            <input
              type="checkbox"
              checked={jobsEnabled}
              onChange={(e) => setJobsEnabled(e.target.checked)}
              className="accent-sky-500"
            />
            Career-site job polling
          </label>
          <label className="flex items-center gap-2 text-xs text-neutral-400">
            Every
            <input
              type="number"
              min={0.25}
              max={168}
              step={0.25}
              value={jobsHours}
              onChange={(e) => setJobsHours(e.target.value)}
              className="w-20 rounded-md bg-neutral-900 px-2 py-1 text-sm text-neutral-100 outline-none focus:ring-1 focus:ring-sky-500"
            />
            hours
          </label>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => void save()}
          disabled={pending || !dirty}
          className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
        >
          {pending ? 'Saving…' : 'Save schedule'}
        </button>
        {saved.source === 'custom' && (
          <button
            type="button"
            onClick={() => void reset()}
            disabled={pending}
            className="rounded-lg px-3 py-1.5 text-sm text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-50"
          >
            Use .env defaults
          </button>
        )}
      </div>

      {notice && <p className="mt-2 text-xs text-emerald-400">{notice}</p>}
      {error && <p className="mt-2 text-xs text-red-400">{error}</p>}
    </div>
  )
}
