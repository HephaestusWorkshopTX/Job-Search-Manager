import { useState } from 'react'

interface CoverLetterStyleRulesProps {
  rules: string[]
  busy: boolean
  onAdd: (rule: string) => Promise<void>
  onRemove: (rule: string) => Promise<void>
}

export function CoverLetterStyleRules({
  rules,
  busy,
  onAdd,
  onRemove,
}: CoverLetterStyleRulesProps) {
  const [newRule, setNewRule] = useState('')
  const [adding, setAdding] = useState(false)

  const submit = async () => {
    const trimmed = newRule.trim()
    if (trimmed.length < 3) return
    setAdding(true)
    try {
      await onAdd(trimmed)
      setNewRule('')
    } finally {
      setAdding(false)
    }
  }

  return (
    <div className="flex flex-col gap-2 rounded-lg border border-neutral-800/80 bg-neutral-900/50 p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-neutral-200">
          Standing style rules
        </span>
        <span className="text-neutral-500">
          Saved to your profile and applied to every future cover letter.
        </span>
      </div>

      {rules.length > 0 ? (
        <ul className="flex flex-wrap gap-1.5">
          {rules.map((rule) => (
            <li
              key={rule}
              className="inline-flex items-center gap-1.5 rounded-full border border-sky-900/70 bg-sky-950/40 px-2.5 py-0.5 text-sky-200"
            >
              <span>{rule}</span>
              <button
                type="button"
                aria-label={`Remove style rule: ${rule}`}
                disabled={busy}
                onClick={() => void onRemove(rule)}
                className="rounded-full px-1 text-sky-400 transition-colors hover:bg-sky-900/70 hover:text-white disabled:opacity-50"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-neutral-500">
          No standing rules yet — add preferences like &ldquo;Use contractions and warm conversational tone&rdquo; or &ldquo;Sign off with All the best,&rdquo;.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={newRule}
          onChange={(e) => setNewRule(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              void submit()
            }
          }}
          placeholder="Add a standing writing rule…"
          aria-label="New standing style rule"
          className="min-w-0 flex-1 rounded-md border border-neutral-800 bg-neutral-950 px-2.5 py-1 text-xs text-neutral-200 outline-none placeholder:text-neutral-600 focus:ring-1 focus:ring-sky-500"
        />
        <button
          type="button"
          onClick={() => void submit()}
          disabled={busy || adding || newRule.trim().length < 3}
          className="rounded-md border border-neutral-700 bg-neutral-900 px-2.5 py-1 font-medium text-neutral-200 transition-colors hover:bg-neutral-800 active:bg-neutral-700 disabled:opacity-50"
        >
          {adding ? 'Pinning…' : 'Pin rule'}
        </button>
      </div>
    </div>
  )
}
