import { useCallback, useEffect, useRef, useState } from 'react'
import type { MatchRequirement } from '../types'
import { api } from '../api'
import { matchingSkills } from '../skillMatch'
import { resumeArtifactStale, useResumeFingerprint } from '../hooks/useResumeFingerprint'
import type { Application, MatchAnalysis, MatchVerdict, ResumeItem } from '../types'

const POLL_MS = 5_000
const MAX_POLLS = 72 // ~6 min ceiling for slow local models

const STAGE_LABELS: Record<string, string> = {
  extracting: 'extracting requirements from the posting',
  matching: 'matching requirements against your resume',
}

const VERDICT_STYLES: Record<MatchVerdict, string> = {
  matched: 'bg-emerald-950 text-emerald-300',
  partial: 'bg-amber-950 text-amber-300',
  missing: 'bg-red-950 text-red-300',
}

// Per-requirement verdict as a large glyph; dimmed when the user's
// profile overrides what the resume-only analysis concluded.
const VERDICT_GLYPHS: Record<MatchVerdict, string> = {
  matched: '✓',
  partial: '◐',
  missing: '✗',
}
const VERDICT_GLYPH_STYLES: Record<MatchVerdict, string> = {
  matched: 'text-emerald-400',
  partial: 'text-amber-400',
  missing: 'text-red-400',
}

const ITEM_STYLES: Record<ResumeItem['verdict'], string> = {
  used: 'bg-sky-950 text-sky-300',
  partial: 'bg-neutral-800 text-neutral-300',
  unused: 'bg-neutral-900 text-neutral-500',
}

function Chip({ label, className, title }: { label: string; className: string; title?: string }) {
  return (
    <span
      title={title}
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${className}`}
    >
      {label}
    </span>
  )
}

interface MatchReportProps {
  app: Application
  onClose: () => void
  onChanged: () => void
}

export function MatchReport({ app: initial, onClose, onChanged }: MatchReportProps) {
  const [app, setApp] = useState(initial)
  const [polls, setPolls] = useState(0)
  const [actionError, setActionError] = useState<string | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const notified = useRef(false)

  const analysis = app.match_analysis
  const running = analysis?.status === 'running'
  const resumeFp = useResumeFingerprint()
  const analysisStale =
    analysis?.status === 'done' &&
    resumeArtifactStale(analysis.resume_fingerprint, resumeFp)

  // Elapsed-time ticker while a run is in flight — two LLM passes can
  // take minutes, so show the user it's alive and which step it's on.
  useEffect(() => {
    if (!running) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [running])
  const elapsedSecs =
    running && analysis?.started_at
      ? Math.max(0, Math.floor((now - new Date(analysis.started_at).getTime()) / 1000))
      : null

  // Poll while the backend analysis is running; notify parent once when
  // it settles so pipeline cards pick up the result.
  useEffect(() => {
    if (analysis?.status !== 'running' || polls >= MAX_POLLS) return
    const id = setInterval(() => {
      setPolls((n) => n + 1)
      api
        .getApplication(app.id)
        .then((fresh) => {
          setApp(fresh)
          const status = fresh.match_analysis?.status
          if (status && status !== 'running' && !notified.current) {
            notified.current = true
            onChanged()
          }
        })
        .catch(() => {})
    }, POLL_MS)
    return () => clearInterval(id)
  }, [analysis?.status, app.id, polls, onChanged])

  const rerun = useCallback(async () => {
    setPolls(0)
    notified.current = false
    setActionError(null)
    try {
      // force bypasses the backend's fresh-running guard — a stuck "running"
      // status (e.g. from a restart) must not block a manual retry.
      setApp(await api.analyzeApplication(app.id, true))
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to start match report')
    }
  }, [app.id])

  const requirements = analysis?.requirements ?? []
  const resumeItems = analysis?.resume_items ?? []

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85dvh] w-full max-w-3xl flex-col rounded-xl border border-neutral-700 bg-neutral-900 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-start justify-between gap-3 border-b border-neutral-800 px-5 py-3">
          <div>
            <h3 className="font-semibold">
              {app.kind === 'staffing' ? app.company : `${app.role} · ${app.company}`}
            </h3>
            <p className="text-xs text-neutral-500">
              {analysis?.status === 'done' && analysis.analyzed_at
                ? `analyzed ${new Date(analysis.analyzed_at).toLocaleString()}`
                : 'match report'}
              {analysis?.description_source === 'fetch' && ' · description fetched live'}
            </p>
            {analysisStale && (
              <p className="mt-0.5 text-xs text-amber-400">
                Resume changed since this report — re-run for the current resume.
              </p>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-md px-2 py-1 text-neutral-400 hover:bg-neutral-800 hover:text-neutral-100"
            aria-label="Close"
          >
            ✕
          </button>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {analysis?.status === 'running' && (
            <div className="flex flex-col items-center gap-2 py-10 text-center">
              <div className="h-6 w-6 animate-spin rounded-full border-2 border-sky-500 border-t-transparent" />
              <p className="text-sm text-neutral-300">Generating match report…</p>
              <p className="text-xs text-neutral-400">
                {STAGE_LABELS[analysis.stage ?? ''] ?? 'getting started'}
                {elapsedSecs != null && ` · ${elapsedSecs}s elapsed`}
              </p>
              <p className="text-xs text-neutral-500">
                Local models can take a couple of minutes per pass.
              </p>
              {polls >= MAX_POLLS && (
                <p className="text-xs text-amber-400">
                  This is taking longer than expected — the analysis may have
                  been interrupted. You can re-run it below.
                </p>
              )}
            </div>
          )}

          {analysis?.status === 'error' && (
            <div className="rounded-lg border border-red-900 bg-red-950/40 p-4 text-sm text-red-300">
              {analysis.error}
            </div>
          )}

          {analysis?.status === 'done' && (
            <AnalysisResults
              analysis={analysis}
              requirements={requirements}
              resumeItems={resumeItems}
              onMissingSkillSaved={onChanged}
            />
          )}

          {!analysis && (
            <p className="py-6 text-center text-sm text-neutral-400">
              No match report yet.
            </p>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t border-neutral-800 px-5 py-3">
          <div className="min-w-0">
            {actionError && <p className="text-xs text-red-400">{actionError}</p>}
            {!actionError && (
              <p className="text-xs text-neutral-500">
                {analysis?.status === 'done'
                  ? 'Verdicts are advisory — review before tailoring.'
                  : ''}
              </p>
            )}
          </div>
          <button
            onClick={() => void rerun()}
            disabled={analysis?.status === 'running' && polls < MAX_POLLS}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
          >
            {analysis?.status === 'done' ? 'Re-run match report' : 'Run match report'}
          </button>
        </footer>
      </div>
    </div>
  )
}

const KIND_ORDER = ['must_have', 'nice_to_have', 'responsibility']
const KIND_LABELS: Record<string, string> = {
  must_have: 'Must have',
  nice_to_have: 'Nice to have',
  responsibility: 'Responsibilities',
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind.replace(/_/g, ' ')
}

/** Group requirements by kind, known kinds first then anything else. */
function groupByKind(requirements: MatchRequirement[]): [string, MatchRequirement[]][] {
  const groups = new Map<string, MatchRequirement[]>()
  for (const req of requirements) {
    const list = groups.get(req.kind) ?? []
    list.push(req)
    groups.set(req.kind, list)
  }
  return [...groups.entries()].sort(([a], [b]) => {
    const ia = KIND_ORDER.indexOf(a)
    const ib = KIND_ORDER.indexOf(b)
    return (ia === -1 ? KIND_ORDER.length : ia) - (ib === -1 ? KIND_ORDER.length : ib)
  })
}

interface AnalysisResultsProps {
  analysis: MatchAnalysis
  requirements: NonNullable<MatchAnalysis['requirements']>
  resumeItems: NonNullable<MatchAnalysis['resume_items']>
  /** Called after a missing skill is confirmed and scores rescored. */
  onMissingSkillSaved?: () => void
}

/** Shared requirements-vs-resume report — used by the application
 *  MatchReport modal and the listing detail view. Requirements are
 *  tabbed by kind (must-have / nice-to-have / responsibilities). */
export function AnalysisResults({ analysis, requirements, resumeItems, onMissingSkillSaved }: AnalysisResultsProps) {
  const counts = requirements.reduce<Record<string, number>>((acc, r) => {
    acc[r.verdict] = (acc[r.verdict] ?? 0) + 1
    return acc
  }, {})
  const groups = groupByKind(requirements)
  const [activeKind, setActiveKind] = useState(groups[0]?.[0] ?? '')
  const active = groups.find(([k]) => k === activeKind) ?? groups[0]

  // Missing/confirmed-skill feedback: phrases the user lacks penalize
  // matching JDs; phrases they hold (but aren't resume-worthy) satisfy
  // requirements at match time. The two lists are kept mutually
  // exclusive — saving one removes the phrase from the other.
  const [missingSkills, setMissingSkills] = useState<string[] | null>(null)
  const [confirmedSkills, setConfirmedSkills] = useState<string[] | null>(null)
  const [skillSaving, setSkillSaving] = useState<number | null>(null)
  const [skillError, setSkillError] = useState<string | null>(null)
  const [rescoring, setRescoring] = useState(false)

  useEffect(() => {
    api
      .getProfile()
      .then((p) => {
        setMissingSkills(p?.missing_skills ?? [])
        setConfirmedSkills(p?.confirmed_skills ?? [])
      })
      .catch(() => {
        setMissingSkills([])
        setConfirmedSkills([])
      })
  }, [])

  const norm = (s: string) => s.trim().toLowerCase()
  const savedMissing = new Set((missingSkills ?? []).map(norm))
  const savedConfirmed = new Set((confirmedSkills ?? []).map(norm))

  const rescoreQuietly = async () => {
    setRescoring(true)
    // Scores are stale-marked server-side; rescore so the change is
    // visible immediately rather than on the next poll.
    try {
      await api.scoreListings()
    } catch {
      /* stale marks remain — next /score run picks them up */
    }
    setRescoring(false)
  }

  const confirmMissing = async (idx: number, text: string) => {
    setSkillSaving(idx)
    setSkillError(null)
    try {
      const res = await api.addMissingSkill(text)
      setMissingSkills(res.missing_skills)
      if (savedConfirmed.has(norm(text))) {
        const rm = await api.removeConfirmedSkill(text)
        setConfirmedSkills(rm.confirmed_skills)
      }
      await rescoreQuietly()
      onMissingSkillSaved?.()
    } catch (err) {
      setSkillError(err instanceof Error ? err.message : 'Failed to save')
      setRescoring(false)
    } finally {
      setSkillSaving(null)
    }
  }

  const confirmHave = async (idx: number, text: string) => {
    setSkillSaving(idx)
    setSkillError(null)
    try {
      const res = await api.addConfirmedSkill(text)
      setConfirmedSkills(res.confirmed_skills)
      if (savedMissing.has(norm(text))) {
        const rm = await api.removeMissingSkill(text)
        setMissingSkills(rm.missing_skills)
      }
      await rescoreQuietly()
      onMissingSkillSaved?.()
    } catch (err) {
      setSkillError(err instanceof Error ? err.message : 'Failed to save')
      setRescoring(false)
    } finally {
      setSkillSaving(null)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {analysis.summary && (
        <p className="rounded-lg bg-neutral-800/60 p-3 text-sm text-neutral-200">
          {analysis.summary}
        </p>
      )}
      <div className="flex gap-3 text-xs">
        {analysis.fit_score != null && (
          <span
            className="self-center rounded-full bg-sky-950 px-2.5 py-1 text-sm font-bold text-sky-300"
            title={
              analysis.llm_fit_score != null
                ? `Report score — deterministic rollup of requirement verdicts (must-haves 3x, matched=1/partial=0.5/missing=0). The LLM's own holistic estimate was ${analysis.llm_fit_score}.`
                : 'Report score — deterministic rollup of requirement verdicts (must-haves 3x, matched=1/partial=0.5/missing=0)'
            }
          >
            {analysis.fit_score}
            <span className="ml-1 text-xs font-normal text-sky-400/70">report score</span>
          </span>
        )}
        <Chip label={`${counts.matched ?? 0} matched`} className={VERDICT_STYLES.matched} />
        <Chip label={`${counts.partial ?? 0} partial`} className={VERDICT_STYLES.partial} />
        <Chip label={`${counts.missing ?? 0} missing`} className={VERDICT_STYLES.missing} />
        {analysis.fit_score != null &&
          analysis.llm_fit_score != null &&
          Math.abs(analysis.fit_score - analysis.llm_fit_score) >= 15 && (
            <span
              className="self-center text-amber-400"
              title="The verdict rollup and the LLM's holistic estimate disagree by 15+ points — worth a closer read of the summary and partial/missing verdicts."
            >
              ⚠ scores diverge ({analysis.llm_fit_score} holistic vs{' '}
              {analysis.fit_score} verdicts)
            </span>
          )}
        {rescoring && <span className="self-center text-neutral-500">rescoring matches…</span>}
        {skillError && <span className="self-center text-red-400">{skillError}</span>}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <section>
          <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
            Job requirements
          </h4>
          {groups.length > 1 && (
            <div className="mb-2 flex gap-1">
              {groups.map(([kind, items]) => (
                <button
                  key={kind}
                  onClick={() => setActiveKind(kind)}
                  className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                    kind === active?.[0]
                      ? 'bg-sky-600 text-white'
                      : 'bg-neutral-800 text-neutral-400 hover:bg-neutral-700'
                  }`}
                >
                  {kindLabel(kind)}
                  <span
                    className={`ml-1 ${kind === active?.[0] ? 'text-sky-200' : 'text-neutral-500'}`}
                  >
                    {items.length}
                  </span>
                </button>
              ))}
            </div>
          )}
          <ul className="flex flex-col gap-2">
            {(active?.[1] ?? []).map((req, i) => {
              // Profile-state badges: fuzzy match so a saved phrase like
              // "AWS" flags "cloud services (GCP/AWS)". Shown for every
              // verdict — a confirmed skill under a "missing" verdict means
              // the stored analysis predates the confirmation.
              const confirmedHits = matchingSkills(req.text, confirmedSkills ?? [])
              const missingHits = matchingSkills(req.text, missingSkills ?? [])
              return (
              <li
                key={i}
                className="rounded-lg border border-neutral-800 bg-neutral-950 p-2.5"
              >
                <div className="flex items-start gap-2">
                  <div className="flex flex-col items-center gap-0 pt-0.5">
                    {confirmedHits.length > 0 || missingHits.length > 0 ? (
                      <>
                        <span className="flex items-center gap-1 text-2xl leading-none">
                          {confirmedHits.length > 0 && (
                            <span
                              className="text-emerald-400"
                              title={`Confirmed on your profile: ${confirmedHits.join(', ')}`}
                            >
                              ✓
                            </span>
                          )}
                          {missingHits.length > 0 && (
                            <span
                              className="text-red-400"
                              title={`Saved as a skill you lack: ${missingHits.join(', ')}`}
                            >
                              ✗
                            </span>
                          )}
                        </span>
                        <span
                          className="text-sm leading-none text-neutral-500"
                          title="Overrides the resume-derived verdict below"
                        >
                          ↑
                        </span>
                        <span
                          className={`text-lg leading-none opacity-40 ${
                            VERDICT_GLYPH_STYLES[req.verdict] ?? 'text-neutral-400'
                          }`}
                          title={`${req.verdict} — resume-vs-requirements verdict`}
                        >
                          {VERDICT_GLYPHS[req.verdict] ?? '•'}
                        </span>
                      </>
                    ) : (
                      <span
                        className={`text-2xl leading-none ${
                          VERDICT_GLYPH_STYLES[req.verdict] ?? 'text-neutral-400'
                        }`}
                        title={`${req.verdict} — resume-vs-requirements verdict`}
                      >
                        {VERDICT_GLYPHS[req.verdict] ?? '•'}
                      </span>
                    )}
                  </div>
                  <div className="min-w-0">
                    <p className="text-sm">{req.text}</p>
                    <p className="text-xs text-neutral-500">{req.category}</p>
                    {req.evidence && (
                      <p className="mt-1 text-xs italic text-neutral-400">
                        “{req.evidence}”
                      </p>
                    )}
                    {(req.verdict === 'missing' || req.verdict === 'partial') && (
                      <div className="mt-1.5 flex flex-wrap items-center gap-2">
                        {savedConfirmed.has(norm(req.text)) ? (
                          <span className="text-xs text-sky-400">
                            you have this — counts as held (not added to resume)
                          </span>
                        ) : savedMissing.has(norm(req.text)) ? (
                          <span className="text-xs text-emerald-400">
                            saved to profile — flags matching jobs
                          </span>
                        ) : (
                          <>
                            <button
                              onClick={() => void confirmMissing(i, req.text)}
                              disabled={skillSaving === i}
                              className="rounded border border-neutral-700 px-2 py-0.5 text-xs text-neutral-400 hover:border-amber-600 hover:text-amber-300 disabled:opacity-50"
                            >
                              {skillSaving === i ? 'Saving…' : "I don't have this"}
                            </button>
                            <button
                              onClick={() => void confirmHave(i, req.text)}
                              disabled={skillSaving === i}
                              title="You hold this but it doesn't belong on a resume (e.g. citizenship, work authorization) — satisfies the requirement at match time"
                              className="rounded border border-neutral-700 px-2 py-0.5 text-xs text-neutral-400 hover:border-sky-600 hover:text-sky-300 disabled:opacity-50"
                            >
                              I have this
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </li>
              )
            })}
          </ul>
        </section>
        <section>
          <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500">
            Resume items
          </h4>
          <ul className="flex flex-col gap-1.5">
            {resumeItems.map((item, i) => (
              <li
                key={i}
                className="flex items-center gap-2 rounded-lg border border-neutral-800 bg-neutral-950 px-2.5 py-1.5"
              >
                <Chip label={item.verdict} className={ITEM_STYLES[item.verdict]} />
                <span className="text-sm text-neutral-300">{item.text}</span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  )
}
