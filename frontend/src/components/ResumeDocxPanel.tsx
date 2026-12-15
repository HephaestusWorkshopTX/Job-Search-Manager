import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { UserProfile } from '../types'

type Mode = 'preview' | 'edit'

/** Page-faithful preview of the master .docx plus a markdown edit mode
 * that regenerates the file server-side. Split from ResumeCard to keep
 * both under the component-size convention. */
export function ResumeDocxPanel({
  onChanged,
  reloadKey = 0,
}: {
  onChanged: (p: UserProfile) => void
  /** Bump to re-render the preview after the stored file changes
   *  outside this panel (upload, normalize, delete+re-upload). */
  reloadKey?: number
}) {
  const [mode, setMode] = useState<Mode>('preview')
  const [markdown, setMarkdown] = useState('')
  const [loading, setLoading] = useState<'preview' | 'edit' | 'save' | null>(
    'preview',
  )
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [refreshKey, setRefreshKey] = useState(0)
  const hostRef = useRef<HTMLDivElement>(null)

  const renderPreview = useCallback(async () => {
    const host = hostRef.current
    if (!host) return
    host.innerHTML = ''
    setLoading('preview')
    setError(null)
    try {
      // preview.docx strips section/page-break semantics the renderer
      // can't express — the stored file keeps its real layout.
      const response = await fetch(api.resumePreviewUrl(), {
        cache: 'no-store',
      })
      if (!response.ok) throw new Error(`download failed (${response.status})`)
      const blob = await response.blob()
      const { renderAsync } = await import('docx-preview')
      await renderAsync(blob, host, undefined, {
        className: 'docx',
        inWrapper: true,
        ignoreWidth: false,
        ignoreHeight: false,
        breakPages: true,
        // docx-preview defaults this to true, which forces every
        // sectPr chunk onto its own page — section breaks should only
        // split on real page breaks / page-size changes so continuous
        // column sections flow inline.
        ignoreLastRenderedPageBreak: false,
        renderHeaders: false,
        renderFooters: false,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Preview failed')
    } finally {
      setLoading(null)
    }
  }, [])

  useEffect(() => {
    if (mode !== 'preview') return
    let cancelled = false
    void Promise.resolve().then(() => {
      if (!cancelled) void renderPreview()
    })
    return () => {
      cancelled = true
    }
  }, [mode, refreshKey, reloadKey, renderPreview])

  const startEdit = async () => {
    setLoading('edit')
    setError(null)
    try {
      const { markdown: md } = await api.resumeMarkdown()
      setMarkdown(md)
      setMode('edit')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Edit load failed')
    } finally {
      setLoading(null)
    }
  }

  const save = async () => {
    setLoading('save')
    setError(null)
    setNotice(null)
    try {
      const profile = await api.regenerateResume(markdown)
      onChanged(profile)
      setMode('preview')
      setRefreshKey((k) => k + 1)
      setNotice('Resume regenerated')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setLoading(null)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        {mode === 'preview' ? (
          <button
            onClick={() => void startEdit()}
            disabled={loading !== null}
            className="rounded-lg border border-neutral-700 px-3 py-1 text-xs font-medium text-neutral-200 hover:border-sky-500 hover:text-sky-300 disabled:opacity-50"
          >
            {loading === 'edit' ? 'Loading…' : 'Edit content'}
          </button>
        ) : (
          <>
            <button
              onClick={() => void save()}
              disabled={loading !== null || !markdown.trim()}
              className="rounded-lg bg-sky-600 px-3 py-1 text-xs font-medium hover:bg-sky-500 disabled:opacity-50"
            >
              {loading === 'save' ? 'Saving…' : 'Save & regenerate'}
            </button>
            <button
              onClick={() => {
                setMode('preview')
                setError(null)
              }}
              disabled={loading !== null}
              className="rounded-lg border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:border-neutral-500 disabled:opacity-50"
            >
              Cancel
            </button>
          </>
        )}
        {notice && <span className="text-xs text-emerald-400">{notice}</span>}
        {error && <span className="text-xs text-red-400">{error}</span>}
      </div>
      {mode === 'preview' ? (
        <div className="resume-docx-host max-h-[36rem] overflow-y-auto rounded-lg bg-neutral-800/60 p-3">
          {loading === 'preview' && (
            <p className="p-4 text-xs text-neutral-500">Rendering pages…</p>
          )}
          <div ref={hostRef} />
        </div>
      ) : (
        <textarea
          value={markdown}
          onChange={(e) => setMarkdown(e.target.value)}
          spellCheck={false}
          className="h-96 w-full rounded-lg border border-neutral-700 bg-neutral-950 p-3 font-mono text-xs leading-relaxed text-neutral-200 focus:border-sky-500 focus:outline-none"
          aria-label="Resume markdown"
        />
      )}
      {mode === 'edit' && (
        <p className="text-xs text-neutral-500">
          Markdown: <code>#</code> title, <code>##</code> section,{' '}
          <code>-</code> bullet, <code>**bold**</code>,{' '}
          <code>*italic*</code>. Saving rebuilds the .docx with the
          template's styles.
        </p>
      )}
    </div>
  )
}
