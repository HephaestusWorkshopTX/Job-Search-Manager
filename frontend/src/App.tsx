import { useEffect, useState } from 'react'
import { useApplications } from './hooks/useApplications'
import { api } from './api'
import type { Thread } from './types'
import { DashboardView } from './views/DashboardView'
import { InboxView } from './views/InboxView'
import { JobsView } from './views/JobsView'
import { MaterialsView } from './views/MaterialsView'
import { PipelineView } from './views/PipelineView'
import { ProfileView } from './views/ProfileView'
import { SettingsView } from './views/SettingsView'
import { Logo } from './components/Logo'
import { DetailHost, type DetailRef } from './components/DetailHost'

type Tab = 'dashboard' | 'pipeline' | 'staffing' | 'jobs' | 'materials' | 'inbox' | 'profile' | 'settings'

const TABS: { id: Tab; label: string }[] = [
  { id: 'dashboard', label: 'Dashboard' },
  { id: 'staffing', label: 'Staffing' },
  { id: 'pipeline', label: 'Tracked' },
  { id: 'jobs', label: 'Discover' },
  { id: 'materials', label: 'Materials' },
  { id: 'inbox', label: 'Email' },
  { id: 'profile', label: 'Profile' },
  { id: 'settings', label: 'Settings' },
]

const REVIEW_POLL_MS = 60_000
const DASHBOARD_THREADS_POLL_MS = 60_000

const TAB_IDS = new Set<string>(TABS.map((t) => t.id))

function tabFromHash(): Tab {
  const hash = window.location.hash.replace('#', '')
  return TAB_IDS.has(hash) ? (hash as Tab) : 'dashboard'
}

const DETAIL_HASH_RE = /^#(listing|application)\/(\d+)/

function detailFromHash(): DetailRef | null {
  const match = window.location.hash.match(DETAIL_HASH_RE)
  if (!match) return null
  return {
    kind: match[1] === 'listing' ? 'listing' : 'application',
    id: Number(match[2]),
  }
}

export default function App() {
  const [tab, setTab] = useState<Tab>(tabFromHash)
  const [detailRef, setDetailRef] = useState<DetailRef | null>(detailFromHash)
  const [jobsRefresh, setJobsRefresh] = useState(0)
  const [threads, setThreads] = useState<Thread[]>([])
  const [threadsError, setThreadsError] = useState<string | null>(null)
  const [pendingReview, setPendingReview] = useState(0)
  const [reviewSignal, setReviewSignal] = useState(0)
  const pipeline = useApplications()

  // Dashboard thread data is only needed while that view is visible. Refresh
  // it when returning from Email so a manual sync there cannot leave stale
  // priority counts, then poll while visible for scheduled sync results.
  useEffect(() => {
    if (tab !== 'dashboard') return

    let active = true
    const loadThreads = async () => {
      try {
        const loadedThreads = await api.listThreads()
        if (!active) return
        setThreads(loadedThreads)
        setThreadsError(null)
      } catch (err: unknown) {
        if (!active) return
        setThreadsError(err instanceof Error ? err.message : 'Failed to load threads')
      }
    }

    void loadThreads()
    const id = setInterval(() => void loadThreads(), DASHBOARD_THREADS_POLL_MS)
    return () => {
      active = false
      clearInterval(id)
    }
  }, [tab])

  // Keep the active tab in the URL hash so refresh/back-forward restore it.
  useEffect(() => {
    history.replaceState(null, '', `#${tab}`)
  }, [tab])

  useEffect(() => {
    const onHashChange = () => {
      const detail = detailFromHash()
      if (detail) {
        setDetailRef(detail)
        return
      }
      setDetailRef(null)
      setTab(tabFromHash())
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  const closeDetail = () => {
    setDetailRef(null)
    history.replaceState(null, '', `#${tab}`)
  }

  const onDetailChanged = () => {
    if (detailRef?.kind === 'application') {
      void pipeline.refresh()
    } else {
      setJobsRefresh((n) => n + 1)
    }
  }

  // Unclassified-email badge on the Email tab — polls so new borderline
  // mail surfaces without a manual refresh.
  useEffect(() => {
    const load = () =>
      api
        .listThreads({ review: 'pending' })
        .then((t) => setPendingReview(t.length))
        .catch(() => {})
    load()
    const id = setInterval(load, REVIEW_POLL_MS)
    return () => clearInterval(id)
  }, [])

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex items-center gap-1 border-b border-neutral-800 px-4 py-3">
        <span className="mr-4 flex items-center gap-2 text-sky-400">
          <Logo />
          <h1 className="text-base font-semibold text-neutral-100">Job Search</h1>
        </span>
        <nav className="flex gap-1">
          {TABS.map(({ id, label }) => (
            <button
              key={id}
              onClick={() => {
                setDetailRef(null)
                setTab(id)
              }}
              className={`rounded-lg px-3 py-1.5 text-sm transition-colors ${
                tab === id
                  ? 'bg-neutral-800 text-white'
                  : 'text-neutral-400 hover:bg-neutral-900 hover:text-neutral-200'
              }`}
            >
              {label}
            </button>
          ))}
        </nav>
        {pendingReview > 0 && (
          <button
            onClick={() => {
              setDetailRef(null)
              setTab('inbox')
              setReviewSignal((n) => n + 1)
            }}
            className="ml-auto rounded-lg bg-amber-500 px-3 py-1.5 text-sm font-semibold text-black transition-colors hover:bg-amber-400"
          >
            Review ({pendingReview})
          </button>
        )}
      </header>
      <main className="flex-1">
        {tab === 'dashboard' && (
          <DashboardView
            applications={pipeline.applications}
            threads={threads}
            loading={pipeline.loading}
            error={pipeline.error ?? threadsError}
          />
        )}
        {tab === 'profile' && <ProfileView />}
        {tab === 'settings' && <SettingsView />}
        {tab === 'pipeline' && (
          <PipelineView
            applications={pipeline.applications}
            loading={pipeline.loading}
            error={pipeline.error}
            onStageChange={pipeline.setStage}
            onDelete={pipeline.remove}
            onCreate={pipeline.create}
            onChanged={pipeline.refresh}
            kind="job"
          />
        )}
        {tab === 'staffing' && (
          <PipelineView
            applications={pipeline.applications}
            loading={pipeline.loading}
            error={pipeline.error}
            onStageChange={pipeline.setStage}
            onDelete={pipeline.remove}
            onCreate={pipeline.create}
            onChanged={pipeline.refresh}
            kind="staffing"
            title="Staffing agencies"
            addLabel="Add agency contact"
          />
        )}
        {tab === 'inbox' && <InboxView reviewSignal={reviewSignal} />}
        {tab === 'jobs' && <JobsView refreshSignal={jobsRefresh} />}
        {tab === 'materials' && <MaterialsView />}
      </main>
      {detailRef && (
        <DetailHost
          key={`${detailRef.kind}/${detailRef.id}`}
          detail={detailRef}
          onClose={closeDetail}
          onChanged={onDetailChanged}
        />
      )}
    </div>
  )
}
