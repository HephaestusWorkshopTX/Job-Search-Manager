import { useEffect, useState } from 'react'
import { api } from '../api'
import type { LLMProviderSetting, LLMSettings } from '../types'

interface DraftProvider {
  name: string
  base_url: string
  model: string
  embedding_model: string
  embedding_batch: boolean
  api_key: string
  key_set: boolean
}

function toDraft(p: LLMProviderSetting): DraftProvider {
  return {
    name: p.name,
    base_url: p.base_url,
    model: p.model,
    embedding_model: p.embedding_model ?? '',
    embedding_batch: p.embedding_batch ?? false,
    api_key: '',
    key_set: p.key_set,
  }
}

export function LlmProviders() {
  const [settings, setSettings] = useState<LLMSettings | null>(null)
  const [draft, setDraft] = useState<DraftProvider[] | null>(null)
  const [pending, setPending] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .getLlmSettings()
      .then((s) => {
        if (!cancelled) {
          setSettings(s)
          setDraft(s.providers.map(toDraft))
        }
      })
      .catch(() => {
        if (!cancelled) setSettings({ source: 'env', providers: [] })
      })
    return () => {
      cancelled = true
    }
  }, [])

  const hasNewApiKey = draft !== null && draft.some((d) => d.api_key.trim() !== '')
  const dirty =
    draft !== null &&
    settings !== null &&
    (hasNewApiKey ||
      JSON.stringify(draft.map(({ api_key: _k, key_set: _s, ...rest }) => rest)) !==
        JSON.stringify(
          settings.providers.map((p) => {
            const { api_key: _k, key_set: _s, ...rest } = toDraft(p)
            return rest
          }),
        ))

  const update = (i: number, patch: Partial<DraftProvider>) =>
    setDraft((rows) => rows!.map((r, j) => (j === i ? { ...r, ...patch } : r)))

  const move = (i: number, delta: -1 | 1) =>
    setDraft((rows) => {
      if (!rows) return rows
      const target = i + delta
      if (target < 0 || target >= rows.length) return rows
      const next = [...rows]
      const [item] = next.splice(i, 1)
      next.splice(target, 0, item)
      return next
    })

  const save = async () => {
    if (!draft) return
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      const result = await api.saveLlmSettings(draft)
      setSettings(result)
      setDraft(result.providers.map(toDraft))
      setNotice('LLM providers saved')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save')
    } finally {
      setPending(false)
    }
  }

  const resetToEnv = async () => {
    setPending(true)
    setError(null)
    setNotice(null)
    try {
      const result = await api.saveLlmSettings([])
      setSettings(result)
      setDraft(result.providers.map(toDraft))
      setNotice('Reverted to environment configuration')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to reset')
    } finally {
      setPending(false)
    }
  }

  if (!settings || !draft) {
    return <p className="text-sm text-neutral-500">Loading LLM settings…</p>
  }

  return (
    <div className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-4">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-semibold">LLM providers</h3>
        <span
          className={`rounded-full px-2 py-0.5 text-xs ${
            settings.source === 'custom'
              ? 'bg-sky-950 text-sky-300'
              : 'bg-neutral-800 text-neutral-400'
          }`}
        >
          {settings.source === 'custom' ? 'custom' : 'from .env'}
        </span>
      </div>
      <p className="mt-1 text-xs text-neutral-500">
        Ordered failover chain for match reports — first healthy provider
        wins. Works with any OpenAI-compatible endpoint (Gemini, local
        llama.cpp/LM Studio, OpenRouter…). API keys are stored write-only;
        leave the key field empty to keep the saved one.
      </p>

      <div className="mt-3 flex flex-col gap-2">
        {draft.map((p, i) => (
            <div
              key={i}
              className="rounded-lg border border-neutral-800 bg-neutral-950 p-2 md:grid md:grid-cols-[2rem_8rem_1fr_1fr_10rem_auto] md:items-center md:gap-2"
            >
              <div className="flex flex-col gap-2 md:contents">
              <span className="text-xs text-neutral-500">{i + 1}.</span>
              <input
                value={p.name}
                onChange={(e) => update(i, { name: e.target.value })}
                placeholder="name"
                className="rounded-md bg-neutral-900 px-2 py-1 text-sm outline-none focus:ring-1 focus:ring-sky-500"
              />
              <input
                value={p.base_url}
                onChange={(e) => update(i, { base_url: e.target.value })}
                placeholder="base URL (…/v1)"
                className="rounded-md bg-neutral-900 px-2 py-1 text-sm outline-none focus:ring-1 focus:ring-sky-500"
              />
              <input
                value={p.model}
                onChange={(e) => update(i, { model: e.target.value })}
                placeholder="model"
                className="rounded-md bg-neutral-900 px-2 py-1 text-sm outline-none focus:ring-1 focus:ring-sky-500"
              />
              <input
                type="password"
                value={p.api_key}
                onChange={(e) => update(i, { api_key: e.target.value })}
                placeholder={p.key_set ? 'key saved — enter to replace' : 'api key (optional)'}
                autoComplete="off"
                className="rounded-md bg-neutral-900 px-2 py-1 text-sm outline-none focus:ring-1 focus:ring-sky-500"
              />
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => move(i, -1)}
                  disabled={i === 0}
                  aria-label="Move provider up"
                  className="rounded-md px-1.5 py-1 text-xs text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  type="button"
                  onClick={() => move(i, 1)}
                  disabled={i === draft.length - 1}
                  aria-label="Move provider down"
                  className="rounded-md px-1.5 py-1 text-xs text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  type="button"
                  onClick={() => setDraft((rows) => rows!.filter((_, j) => j !== i))}
                  className="rounded-md px-2 py-1 text-xs text-neutral-500 hover:bg-neutral-800 hover:text-red-400"
                >
                  remove
                </button>
              </div>
              </div>
              <div className="mt-2 flex items-center gap-3 md:col-span-6 md:mt-0">
                <input
                  value={p.embedding_model}
                  onChange={(e) => update(i, { embedding_model: e.target.value })}
                  placeholder="embedding model (optional)"
                  className="flex-1 rounded-md bg-neutral-900 px-2 py-1 text-sm outline-none focus:ring-1 focus:ring-sky-500"
                />
                <label className="flex items-center gap-1.5 text-xs text-neutral-400">
                  <input
                    type="checkbox"
                    checked={p.embedding_batch}
                    onChange={(e) => update(i, { embedding_batch: e.target.checked })}
                    className="accent-sky-500"
                  />
                  batch embeddings
                </label>
              </div>
            </div>
        ))}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          onClick={() =>
            setDraft((rows) => [
              ...(rows ?? []),
              {
                name: '',
                base_url: '',
                model: '',
                embedding_model: '',
                embedding_batch: false,
                api_key: '',
                key_set: false,
              },
            ])
          }
          className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800"
        >
          + Add provider
        </button>
        <button
          onClick={() => void save()}
          disabled={pending || !dirty}
          className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
        >
          {pending ? 'Saving…' : 'Save providers'}
        </button>
        {settings.source === 'custom' && (
          <button
            onClick={() => void resetToEnv()}
            disabled={pending}
            className="rounded-lg px-3 py-1.5 text-sm text-neutral-400 hover:bg-neutral-800 hover:text-neutral-200 disabled:opacity-50"
          >
            Use .env config
          </button>
        )}
      </div>

      {notice && <p className="mt-2 text-xs text-emerald-400">{notice}</p>}
      {error && <p className="mt-2 text-xs text-red-400">{error}</p>}
    </div>
  )
}
