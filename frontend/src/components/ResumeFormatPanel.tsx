import { useState } from 'react'
import { api } from '../api'
import type { FormatFinding } from '../types'

/** Formatting check + normalize for the .docx master resume.
 *  Deterministic findings (mixed heading styles, manual bullets,
 *  body format drift) with per-finding and fix-all apply. */
export function ResumeFormatPanel({
  onApplied,
}: {
  /** Called after a normalize applies — the stored file changed, so
   *  siblings like the page preview should reload. */
  onApplied?: () => void
}) {
  const [findings, setFindings] = useState<FormatFinding[] | null>(null)
  const [checked, setChecked] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const check = async () => {
    setBusy('check')
    setError(null)
    setNotice(null)
    try {
      const res = await api.resumeFormatReport()
      setFindings(res.findings)
      setChecked(true)
      if (res.findings.length === 0) setNotice('Formatting looks consistent')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Check failed')
    } finally {
      setBusy(null)
    }
  }

  const apply = async (ids: string[]) => {
    if (ids.length === 0 || busy) return
    setBusy(ids.length === 1 ? ids[0] : 'all')
    setError(null)
    setNotice(null)
    try {
      const res = await api.normalizeResume(ids)
      setFindings(res.findings)
      setNotice(
        res.applied === 1
          ? 'Applied 1 fix'
          : `Applied ${res.applied} fixes`,
      )
      onApplied?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Fix failed')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-3">
        <button
          onClick={() => void check()}
          disabled={busy !== null}
          className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
        >
          {busy === 'check' ? 'Checking…' : 'Check formatting'}
        </button>
        {checked && (findings?.length ?? 0) > 0 && (
          <button
            onClick={() => void apply(findings!.map((f) => f.id))}
            disabled={busy !== null}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
          >
            {busy === 'all' ? 'Fixing…' : 'Fix all'}
          </button>
        )}
        {notice && <span className="text-xs text-emerald-400">{notice}</span>}
        {error && <span className="text-xs text-red-400">{error}</span>}
      </div>
      {checked && findings !== null && findings.length > 0 && (
        <ul className="flex flex-col gap-2">
          {findings.map((f) => (
            <li
              key={f.id}
              className="rounded-lg border border-neutral-800 bg-neutral-950 p-3"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-neutral-200">
                    {f.title}
                  </p>
                  <p className="mt-0.5 text-xs text-neutral-500">{f.detail}</p>
                  <p className="mt-1 text-xs text-sky-400/90">
                    {f.suggestion}
                  </p>
                </div>
                <button
                  onClick={() => void apply([f.id])}
                  disabled={busy !== null}
                  className="shrink-0 rounded border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-sky-600 hover:text-sky-300 disabled:opacity-50"
                >
                  {busy === f.id ? 'Fixing…' : 'Fix'}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
