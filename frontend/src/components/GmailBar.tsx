import { api } from '../api'
import type { GmailStatus } from '../types'

interface GmailBarProps {
  gmail: GmailStatus | null
  syncing: boolean
  connecting: boolean
  onSyncingChange: (v: boolean) => void
  onConnectingChange: (v: boolean) => void
  onSynced: () => Promise<void>
  onError: (message: string | null) => void
  onNotice: (message: string | null) => void
}

export function GmailBar({
  gmail,
  syncing,
  connecting,
  onSyncingChange,
  onConnectingChange,
  onSynced,
  onError,
  onNotice,
}: GmailBarProps) {
  const connect = async () => {
    onConnectingChange(true)
    onError(null)
    try {
      const { url } = await api.gmailAuthUrl()
      window.location.href = url
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Failed to start Gmail auth')
      onConnectingChange(false)
    }
  }

  const syncNow = async () => {
    onSyncingChange(true)
    onError(null)
    onNotice(null)
    try {
      const stats = await api.gmailSyncNow()
      onNotice(
        `Synced: ${stats.threads_new} new, ${stats.threads_updated} updated, ` +
          `${stats.messages_new} messages, ${stats.linked} linked` +
          (stats.gmail_starred ? `, ${stats.gmail_starred} starred in Gmail` : '') +
          (stats.gmail_star_deferred
            ? `, ${stats.gmail_star_deferred} star${stats.gmail_star_deferred === 1 ? '' : 's'} deferred — reconnect Gmail`
            : '') +
          (stats.errors.length ? ` (${stats.errors.length} errors)` : ''),
      )
      await onSynced()
    } catch (err) {
      onError(err instanceof Error ? err.message : 'Sync failed')
    } finally {
      onSyncingChange(false)
    }
  }

  if (!gmail) return null
  if (!gmail.connected) {
    if (!gmail.configured) {
      return <span className="text-xs text-neutral-500">Gmail not configured</span>
    }
    return (
      <button
        onClick={() => void connect()}
        disabled={connecting}
        className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
      >
        {connecting ? 'Redirecting…' : 'Connect Gmail'}
      </button>
    )
  }
  return (
    <div className="flex items-center gap-2">
      <span className="rounded-full bg-emerald-950 px-2 py-0.5 text-xs text-emerald-300">
        {gmail.email ?? 'Gmail connected'}
      </span>
      {!gmail.can_star && (
        <button
          onClick={() => void connect()}
          disabled={connecting}
          title="The current Gmail grant cannot update messages; reconnecting requests access to star priority outreach after gmail.modify is enabled in Google Cloud"
          className="rounded-lg bg-amber-600 px-3 py-1.5 text-sm font-medium text-black transition-colors hover:bg-amber-500 active:bg-amber-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-amber-300 disabled:opacity-50"
        >
          {connecting ? 'Redirecting…' : 'Reconnect Gmail to enable starring'}
        </button>
      )}
      <button
        onClick={() => void syncNow()}
        disabled={syncing}
        className="rounded-lg bg-neutral-800 px-3 py-1.5 text-sm font-medium hover:bg-neutral-700 disabled:opacity-50"
      >
        {syncing ? 'Syncing…' : 'Sync now'}
      </button>
    </div>
  )
}
