import { useEffect, useState } from 'react'
import { api } from '../api'
import type { GmailCredentialsSummary, GmailStatus } from '../types'

function timeAgo(iso: string): string {
  const seconds = Math.floor((Date.now() - new Date(iso).getTime()) / 1000)
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

export function GmailSettingsCard() {
  const [gmail, setGmail] = useState<GmailStatus | null>(null)
  const [creds, setCreds] = useState<GmailCredentialsSummary | null>(null)
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [redirectUri, setRedirectUri] = useState('')
  const [showCreds, setShowCreds] = useState(false)
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = async () => {
    const [status, summary] = await Promise.all([
      api.gmailStatus(),
      api.getGmailCredentials(),
    ])
    setGmail(status)
    setCreds(summary)
    setClientId(summary.client_id)
    setClientSecret('')
    setRedirectUri(summary.redirect_uri)
  }

  useEffect(() => {
    let cancelled = false
    Promise.all([api.gmailStatus(), api.getGmailCredentials()])
      .then(([status, summary]) => {
        if (cancelled) return
        setGmail(status)
        setCreds(summary)
        setClientId(summary.client_id)
        setClientSecret('')
        setRedirectUri(summary.redirect_uri)
      })
      .catch(() => {
        if (!cancelled) setGmail(null)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const connect = async () => {
    setPending(true)
    setError(null)
    try {
      const { url } = await api.gmailAuthUrl()
      window.location.href = url
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start Gmail auth')
      setPending(false)
    }
  }

  const disconnect = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      await api.gmailDisconnect()
      await refresh()
      setNotice('Gmail disconnected')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to disconnect')
    } finally {
      setPending(false)
    }
  }

  const saveCreds = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      await api.saveGmailCredentials({
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: redirectUri,
      })
      await refresh()
      setNotice('Gmail OAuth credentials saved')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save credentials')
    } finally {
      setPending(false)
    }
  }

  const resetCreds = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      await api.saveGmailCredentials({ client_id: '', client_secret: '', redirect_uri: '' })
      await refresh()
      setNotice('Reverted to .env Gmail credentials')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reset credentials')
    } finally {
      setPending(false)
    }
  }

  const credsDirty =
    creds !== null &&
    (clientId !== creds.client_id ||
      clientSecret.trim() !== '' ||
      redirectUri !== creds.redirect_uri)

  return (
    <div className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold">Email account</h3>
          {creds && (
            <span
              className={`rounded-full px-2 py-0.5 text-xs ${
                creds.source === 'custom'
                  ? 'bg-sky-950 text-sky-300'
                  : 'bg-neutral-800 text-neutral-400'
              }`}
            >
              {creds.source === 'custom' ? 'custom OAuth' : 'OAuth from .env'}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => setShowCreds((v) => !v)}
          className="text-xs text-sky-400 hover:text-sky-300"
        >
          {showCreds ? 'Hide OAuth credentials' : 'Configure OAuth credentials'}
        </button>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
        <span className="text-neutral-300">{gmail?.email ?? 'Not connected'}</span>
        <span
          className={`rounded-full px-2 py-0.5 text-xs ${
            gmail?.connected
              ? 'bg-emerald-950 text-emerald-300'
              : 'bg-neutral-800 text-neutral-400'
          }`}
        >
          {gmail?.connected ? 'connected' : 'not connected'}
        </span>
        {gmail?.last_sync_at && (
          <span className="text-xs text-neutral-500">
            last sync {timeAgo(gmail.last_sync_at)}
          </span>
        )}
        {gmail?.connected ? (
          <button
            type="button"
            onClick={() => void disconnect()}
            disabled={pending}
            className="rounded-lg border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:bg-neutral-800 hover:text-red-300 disabled:opacity-50"
          >
            {pending ? 'Working…' : 'Disconnect Gmail'}
          </button>
        ) : gmail?.configured ? (
          <button
            type="button"
            onClick={() => void connect()}
            disabled={pending}
            className="rounded-lg bg-sky-600 px-3 py-1 text-xs font-medium hover:bg-sky-500 disabled:opacity-50"
          >
            {pending ? 'Redirecting…' : 'Connect Gmail'}
          </button>
        ) : null}
      </div>

      {gmail?.connected && !gmail.can_star && (
        <div className="mt-3 rounded-lg border border-amber-800 bg-amber-950/30 p-3">
          <p className="text-xs text-amber-200">
            The current Gmail grant cannot update messages. After confirming
            gmail.modify is on the Google Cloud consent screen, reconnect Gmail
            to enable starring high-priority recruiter outreach.
          </p>
          <button
            type="button"
            onClick={() => void connect()}
            disabled={pending}
            className="mt-2 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-black transition-colors hover:bg-amber-500 active:bg-amber-700 focus-visible:outline focus-visible:outline-1 focus-visible:outline-amber-300 disabled:opacity-50"
          >
            {pending ? 'Redirecting…' : 'Reconnect Gmail to enable starring'}
          </button>
        </div>
      )}

      {showCreds && (
        <div className="mt-3 flex flex-col gap-2 rounded-lg border border-neutral-800 bg-neutral-950 p-3">
          <p className="text-xs text-neutral-500">
            Optional UI override for Google OAuth Web client credentials. Secret is
            stored write-only in the data directory.
          </p>
          <input
            value={clientId}
            onChange={(e) => setClientId(e.target.value)}
            placeholder="Google OAuth Client ID"
            className="rounded-md bg-neutral-900 px-2 py-1.5 text-sm outline-none focus:ring-1 focus:ring-sky-500"
          />
          <input
            type="password"
            value={clientSecret}
            onChange={(e) => setClientSecret(e.target.value)}
            placeholder={
              creds?.secret_set ? 'secret saved — enter to replace' : 'Google OAuth Client Secret'
            }
            autoComplete="off"
            className="rounded-md bg-neutral-900 px-2 py-1.5 text-sm outline-none focus:ring-1 focus:ring-sky-500"
          />
          <input
            value={redirectUri}
            onChange={(e) => setRedirectUri(e.target.value)}
            placeholder="Redirect URI override (optional, defaults to <origin>/api/gmail/callback)"
            className="rounded-md bg-neutral-900 px-2 py-1.5 text-sm outline-none focus:ring-1 focus:ring-sky-500"
          />
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void saveCreds()}
              disabled={pending || !credsDirty}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium hover:bg-sky-500 disabled:opacity-50"
            >
              {pending ? 'Saving…' : 'Save credentials'}
            </button>
            {creds?.source === 'custom' && (
              <button
                type="button"
                onClick={() => void resetCreds()}
                disabled={pending}
                className="rounded-lg px-3 py-1.5 text-xs text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-50"
              >
                Use .env config
              </button>
            )}
          </div>
        </div>
      )}

      {notice && <p className="mt-2 text-xs text-emerald-400">{notice}</p>}
      {error && <p className="mt-2 text-xs text-red-400">{error}</p>}
    </div>
  )
}
