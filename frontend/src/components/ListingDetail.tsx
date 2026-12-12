import { useEffect, useState } from 'react'
import { api } from '../api'
import type { JobListing, MatchAnalysis } from '../types'
import { AnalysisResults } from './MatchReport'

const POLL_MS = 4_000
const MAX_POLLS = 90 // ~6 min ceiling for slow local models

const STAGE_LABELS: Record<string, string> = {
  extracting: 'extracting requirements from the posting',
  matching: 'matching requirements against your resume',
  writing: 'writing tailored resume',
}

const BREAKDOWN_LABELS: Record<string, string> = {
  domain: 'Role domains',
  semantic: 'Resume similarity',
  keywords: 'Keyword coverage',
}

interface ListingDetailProps {
  listing: JobListing
  onClose: () => void
  onChanged?: () => void
}

export function ListingDetail({ listing: initial, onClose, onChanged }: ListingDetailProps) {
  const [listing, setListing] = useState(initial)
  const [polls, setPolls] = useState(0)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState<'analyze' | 'resume' | 'save' | 'dismiss' | null>(null)
  const [now, setNow] = useState(() => Date.now())

  const analysis = listing.match_analysis
  const tailored = listing.tailored_resume
  const analysisRunning = analysis?.status === 'running'
  const resumeRunning = tailored?.status === 'running'
  const anyRunning = analysisRunning || resumeRunning

  // Refetch while either LLM job runs; both settle into the same row.
  useEffect(() => {
    if (!anyRunning || polls >= MAX_POLLS) return
    const id = setInterval(async () => {
      setPolls((p) => p + 1)
      try {
        setListing(await api.getListing(listing.id))
      } catch {
        // transient poll failure — next tick retries
      }
    }, POLL_MS)
    return () => clearInterval(id)
  }, [anyRunning, polls, listing.id])

  useEffect(() => {
    if (!anyRunning) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [anyRunning])

  const runAnalysis = async (force: boolean) => {
    setBusy('analyze')
    setActionError(null)
    try {
      setListing(await api.analyzeListing(listing.id, force))
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'analysis failed')
    } finally {
      setBusy(null)
    }
  }

  const runTailor = async (force: boolean) => {
    setBusy('resume')
    setActionError(null)
    try {
      setListing(await api.tailorListingResume(listing.id, force))
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'resume generation failed')
    } finally {
      setBusy(null)
    }
  }

  const save = async () => {
    setBusy('save')
    setActionError(null)
    try {
      await api.saveListing(listing.id)
      onChanged?.()
      onClose()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'save failed')
      setBusy(null)
    }
  }

  const dismiss = async () => {
    setBusy('dismiss')
    setActionError(null)
    try {
      await api.dismissListing(listing.id)
      onChanged?.()
      onClose()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'dismiss failed')
      setBusy(null)
    }
  }

  const elapsed = (started?: string) =>
    started ? Math.max(0, Math.floor((now - new Date(started).getTime()) / 1000)) : null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[90dvh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-neutral-800 bg-neutral-900 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-start justify-between gap-3 border-b border-neutral-800 px-5 py-4">
          <div className="min-w-0">
            <p className="truncate text-xs uppercase tracking-wide text-neutral-500">
              {listing.company} · {listing.source}
            </p>
            <h2 className="mt-0.5 text-lg font-semibold text-neutral-100">{listing.title}</h2>
            <p className="mt-1 text-sm text-neutral-400">
              {listing.location ?? 'Location unspecified'}
              {listing.seniority ? ` · ${listing.seniority}` : ''}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <a
              href={listing.url}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-neutral-700 px-2.5 py-1 text-xs text-neutral-300 hover:bg-neutral-800"
            >
              Open ↗
            </a>
            <button
              onClick={onClose}
              className="rounded-lg px-2 py-1 text-neutral-500 hover:bg-neutral-800 hover:text-neutral-200"
              aria-label="Close"
            >
              ✕
            </button>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          <ScoreSection listing={listing} />

          {listing.description && (
            <details className="mt-4 rounded-lg border border-neutral-800 bg-neutral-950">
              <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-neutral-300">
                Job description
              </summary>
              <pre className="max-h-80 overflow-y-auto whitespace-pre-wrap px-3 pb-3 text-xs text-neutral-400">
                {listing.description}
              </pre>
            </details>
          )}

          <div className="mt-5 flex flex-wrap gap-2">
            <button
              onClick={() => void runAnalysis(analysis?.status === 'done')}
              disabled={busy !== null || analysisRunning}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
            >
              {analysisRunning
                ? `Analyzing… ${STAGE_LABELS[analysis?.stage ?? ''] ?? ''}`
                : analysis?.status === 'done'
                  ? 'Re-run analysis'
                  : 'Run match analysis'}
            </button>
            <button
              onClick={() => void runTailor(tailored?.status === 'done')}
              disabled={busy !== null || resumeRunning}
              className="rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium hover:bg-violet-500 disabled:opacity-50"
            >
              {resumeRunning
                ? `Generating… ${STAGE_LABELS[tailored?.stage ?? ''] ?? ''}`
                : tailored?.status === 'done'
                  ? 'Re-generate resume'
                  : 'Generate tailored resume'}
            </button>
            {listing.status === 'new' && (
              <>
                <button
                  onClick={() => void save()}
                  disabled={busy !== null}
                  className="rounded-lg bg-emerald-700 px-3 py-1.5 text-sm font-medium hover:bg-emerald-600 disabled:opacity-50"
                >
                  {busy === 'save' ? 'Saving…' : 'Save to pipeline'}
                </button>
                <button
                  onClick={() => void dismiss()}
                  disabled={busy !== null}
                  className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
                >
                  {busy === 'dismiss' ? 'Dismissing…' : 'Dismiss'}
                </button>
              </>
            )}
          </div>
          {actionError && <p className="mt-2 text-sm text-red-400">{actionError}</p>}

          {(analysisRunning || analysis?.status === 'error') && (
            <section className="mt-6">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
                Match analysis
              </h3>
              {analysisRunning ? (
                <p className="text-sm text-neutral-400">
                  {STAGE_LABELS[analysis?.stage ?? ''] ?? 'working'}
                  {elapsed(analysis?.started_at) !== null &&
                    ` · ${elapsed(analysis?.started_at)}s elapsed`}
                </p>
              ) : (
                <p className="text-sm text-red-400">
                  Analysis failed: {analysis?.error ?? 'unknown error'}
                </p>
              )}
            </section>
          )}

          {analysis?.status === 'done' && analysis.requirements && (
            <section className="mt-6">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
                Match analysis
              </h3>
              <AnalysisResults
                analysis={analysis as MatchAnalysis}
                requirements={analysis.requirements}
                resumeItems={analysis.resume_items ?? []}
              />
            </section>
          )}

          {(resumeRunning || tailored?.status === 'error' || tailored?.status === 'done') && (
            <section className="mt-6">
              <div className="mb-2 flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                  Tailored resume
                </h3>
                {tailored?.status === 'done' && tailored.markdown && (
                  <div className="flex gap-2 text-xs">
                    <button
                      onClick={() => downloadMarkdown(tailored.markdown!)}
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                    >
                      Download .md
                    </button>
                    <a
                      href={api.listingResumePdfUrl(listing.id)}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded border border-neutral-700 px-2 py-1 text-neutral-300 hover:bg-neutral-800"
                    >
                      View PDF
                    </a>
                  </div>
                )}
              </div>
              {resumeRunning ? (
                <p className="text-sm text-neutral-400">
                  {STAGE_LABELS[tailored?.stage ?? ''] ?? 'working'}
                  {elapsed(tailored?.started_at) !== null &&
                    ` · ${elapsed(tailored?.started_at)}s elapsed`}
                </p>
              ) : tailored?.status === 'error' ? (
                <p className="text-sm text-red-400">
                  Resume generation failed: {tailored.error ?? 'unknown error'}
                </p>
              ) : (
                tailored?.markdown && (
                  <div className="rounded-lg border border-neutral-800 bg-neutral-950 p-4">
                    <MarkdownLite text={tailored.markdown} />
                  </div>
                )
              )}
            </section>
          )}
        </div>

        <footer className="flex items-center justify-between border-t border-neutral-800 px-5 py-3 text-xs text-neutral-500">
          <span>Last seen {new Date(listing.last_seen_at).toLocaleDateString()}</span>
          <button onClick={onClose} className="text-neutral-400 hover:text-neutral-200">
            Close
          </button>
        </footer>
      </div>
    </div>
  )
}

function ScoreSection({ listing }: { listing: JobListing }) {
  const breakdown = listing.match_breakdown
  const score = listing.match_score
  if (score == null && !breakdown) {
    return <p className="text-sm text-neutral-500">Not scored yet.</p>
  }
  return (
    <section className="rounded-lg border border-neutral-800 bg-neutral-950 p-4">
      <div className="flex items-baseline gap-3">
        <span className="text-3xl font-bold text-neutral-100">
          {score != null ? Math.round(score) : '—'}
        </span>
        <span className="text-sm text-neutral-500">match score</span>
      </div>
      {breakdown && (
        <div className="mt-3 flex flex-col gap-2">
          {(['domain', 'semantic', 'keywords'] as const).map((key) => {
            const value = breakdown[key]
            if (value == null) return null
            const raw = breakdown.raw?.[key]
            return (
              <div key={key} className="flex items-center gap-3 text-xs">
                <span className="w-32 shrink-0 text-neutral-400">
                  {BREAKDOWN_LABELS[key]}
                </span>
                <div className="h-2 flex-1 overflow-hidden rounded-full bg-neutral-800">
                  <div
                    className="h-full rounded-full bg-sky-600"
                    style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
                  />
                </div>
                <span
                  className="w-20 shrink-0 text-right text-neutral-500"
                  title={raw != null ? `raw ${raw.toFixed(1)}` : undefined}
                >
                  {Math.round(value)}
                  {raw != null && <span className="text-neutral-600"> ({raw.toFixed(0)})</span>}
                </span>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

/** Minimal Markdown renderer — headings, bullets, bold. The tailored
 *  resume prompt constrains output to this subset. */
function MarkdownLite({ text }: { text: string }) {
  const lines = text.split('\n')
  return (
    <div className="flex flex-col gap-1 text-sm text-neutral-300">
      {lines.map((line, i) => {
        const key = i
        const heading = /^(#{1,3})\s+(.*)$/.exec(line)
        if (heading) {
          const size = heading[1].length === 1 ? 'text-base' : 'text-sm'
          return (
            <p key={key} className={`${size} font-semibold text-neutral-100`}>
              <InlineMd text={heading[2]} />
            </p>
          )
        }
        const bullet = /^\s*[-*•]\s+(.*)$/.exec(line)
        if (bullet) {
          return (
            <p key={key} className="pl-4">
              <span className="text-neutral-500">•</span> <InlineMd text={bullet[1]} />
            </p>
          )
        }
        if (/^\s*\d+[.)]\s+/.test(line)) {
          return (
            <p key={key} className="pl-4">
              <InlineMd text={line.trim()} />
            </p>
          )
        }
        if (line.trim() === '') return <div key={key} className="h-1" />
        return (
          <p key={key}>
            <InlineMd text={line} />
          </p>
        )
      })}
    </div>
  )
}

function InlineMd({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g)
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith('**') && part.endsWith('**') ? (
          <strong key={i} className="font-semibold text-neutral-100">
            {part.slice(2, -2)}
          </strong>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  )
}

function downloadMarkdown(markdown: string) {
  const blob = new Blob([markdown], { type: 'text/markdown' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = 'tailored-resume.md'
  a.click()
  URL.revokeObjectURL(url)
}
