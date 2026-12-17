import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { ApplicationMaterial, MaterialKind } from '../types'
import { CARD_CLASS, timeAgo } from '../components/jobcard-utils'
import { TrashIcon } from '../components/badges'

const KIND_FILTERS: { id: MaterialKind | 'all'; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'resume', label: 'Resumes' },
  { id: 'cover_letter', label: 'Cover letters' },
]

const KIND_LABELS: Record<MaterialKind, string> = {
  resume: 'resume',
  cover_letter: 'cover letter',
}

const ORIGIN_LABELS: Record<ApplicationMaterial['origin'], string> = {
  uploaded: 'uploaded',
  generated: 'generated',
  imported: 'imported',
}

const ACCEPT = '.pdf,.docx,.txt,.md'

export function MaterialsView() {
  const [materials, setMaterials] = useState<ApplicationMaterial[]>([])
  const [kind, setKind] = useState<MaterialKind | 'all'>('all')
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [importKind, setImportKind] = useState<MaterialKind | 'auto'>('auto')
  const [expanded, setExpanded] = useState<number | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    setMaterials(
      await api.listMaterials({
        kind: kind === 'all' ? undefined : kind,
        q: q || undefined,
      }),
    )
  }, [kind, q])

  useEffect(() => {
    let cancelled = false
    api
      .listMaterials({ kind: kind === 'all' ? undefined : kind, q: q || undefined })
      .then((rows) => {
        if (!cancelled) setMaterials(rows)
      })
      .catch((err: unknown) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : 'Failed to load materials')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [kind, q])

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return
    setImporting(true)
    setError(null)
    setNotice(null)
    try {
      const result = await api.uploadMaterials(Array.from(files), importKind)
      const failed = result.errors.length
      setNotice(
        `Imported ${result.materials.length} file${result.materials.length === 1 ? '' : 's'}` +
          (failed ? ` — ${failed} failed` : ''),
      )
      if (failed) setError(result.errors.join('\n'))
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Import failed')
    } finally {
      setImporting(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  const addBlank = async () => {
    setError(null)
    try {
      const created = await api.createMaterial({
        kind: kind === 'all' ? 'resume' : kind,
        filename: kind === 'cover_letter' ? 'cover-letter.txt' : 'resume.txt',
        text: '',
      })
      setExpanded(created.id)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create')
    }
  }

  return (
    <div className="flex flex-col gap-4 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Materials</h2>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs text-neutral-400">
            <span>Import as:</span>
            <select
              aria-label="Import document type"
              value={importKind}
              onChange={(e) => setImportKind(e.target.value as MaterialKind | 'auto')}
              className="rounded-lg border border-neutral-800 bg-neutral-900 px-2.5 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
              title="Choose Resume, Cover letter, or Auto-detect before importing files"
            >
              <option value="auto">Auto-detect</option>
              <option value="resume">Resumes</option>
              <option value="cover_letter">Cover letters</option>
            </select>
          </label>
          <input
            ref={fileInput}
            type="file"
            multiple
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => void importFiles(e.target.files)}
          />
          <button
            onClick={() => fileInput.current?.click()}
            disabled={importing}
            className="rounded-lg border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:bg-neutral-800 disabled:opacity-50"
          >
            {importing ? 'Importing…' : 'Import files'}
          </button>
          <button
            onClick={() => void addBlank()}
            className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500"
          >
            New document
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {KIND_FILTERS.map((f) => (
          <button
            key={f.id}
            onClick={() => setKind(f.id)}
            className={`rounded-full px-3 py-1 text-xs font-medium ${
              kind === f.id
                ? 'bg-sky-600 text-white'
                : 'bg-neutral-800 text-neutral-400 hover:bg-neutral-700'
            }`}
          >
            {f.label}
          </button>
        ))}
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search filename, role, company…"
          className="ml-auto w-64 rounded-lg bg-neutral-900 px-3 py-1.5 text-sm text-neutral-200 outline-none placeholder:text-neutral-600 focus:ring-1 focus:ring-sky-500"
        />
      </div>

      <p className="text-xs text-neutral-500">
        Past resumes and cover letters — imported from local files or
        generated. Used as style references when tailoring new documents.
      </p>

      {notice && <p className="text-sm text-emerald-400">{notice}</p>}
      {error && (
        <p className="whitespace-pre-line text-sm text-red-400">{error}</p>
      )}
      {loading && <p className="text-neutral-400">Loading materials…</p>}
      {!loading && !error && materials.length === 0 && (
        <div className="rounded-xl border border-dashed border-neutral-800 p-8 text-center text-neutral-400">
          <p>No materials yet.</p>
          <p className="mt-1 text-xs">
            Import resumes and cover letters from your Job Search folder —
            .pdf, .docx, .txt, and .md all work.
          </p>
        </div>
      )}

      <ul className="flex flex-col gap-2">
        {materials.map((material) => (
          <MaterialCard
            key={material.id}
            material={material}
            expanded={expanded === material.id}
            onToggle={() =>
              setExpanded(expanded === material.id ? null : material.id)
            }
            onChanged={async () => {
              setExpanded(null)
              await load()
            }}
            onDeleted={async () => {
              setExpanded(null)
              await load()
            }}
          />
        ))}
      </ul>
    </div>
  )
}

function MaterialCard({
  material,
  expanded,
  onToggle,
  onChanged,
  onDeleted,
}: {
  material: ApplicationMaterial
  expanded: boolean
  onToggle: () => void
  onChanged: () => void
  onDeleted: () => void
}) {
  return (
    <li className={CARD_CLASS}>
      <button onClick={onToggle} className="w-full text-left">
        <div className="flex items-baseline gap-2">
          <span className="text-base font-semibold text-neutral-100">
            {material.filename}
          </span>
          <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-400">
            {KIND_LABELS[material.kind]}
          </span>
          <span className="rounded-full bg-neutral-800 px-2 py-0.5 text-xs text-neutral-500">
            {ORIGIN_LABELS[material.origin]}
          </span>
          <span className="ml-auto text-xs text-neutral-500">
            {timeAgo(material.updated_at)}
          </span>
        </div>
        <p className="mt-1 text-sm text-neutral-400">
          {[material.role, material.company].filter(Boolean).join(' · ') ||
            `${material.text.length.toLocaleString()} chars`}
        </p>
      </button>
      {expanded && (
        <MaterialEditor
          material={material}
          onSaved={onChanged}
          onDeleted={onDeleted}
        />
      )}
    </li>
  )
}

function MaterialEditor({
  material,
  onSaved,
  onDeleted,
}: {
  material: ApplicationMaterial
  onSaved: () => void
  onDeleted: () => void
}) {
  const [filename, setFilename] = useState(material.filename)
  const [kind, setKind] = useState<MaterialKind>(material.kind)
  const [role, setRole] = useState(material.role ?? '')
  const [company, setCompany] = useState(material.company ?? '')
  const [notes, setNotes] = useState(material.notes ?? '')
  const [text, setText] = useState(material.text)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const save = async () => {
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      await api.updateMaterial(material.id, {
        filename,
        kind,
        role: role || null,
        company: company || null,
        notes: notes || null,
        text,
      })
      setSaved(true)
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    setDeleting(true)
    setError(null)
    try {
      await api.deleteMaterial(material.id)
      onDeleted()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed')
      setDeleting(false)
    }
  }

  return (
    <div className="mt-3 flex flex-col gap-2 border-t border-neutral-800 pt-3">
      <div className="grid gap-2 sm:grid-cols-3">
        <input
          value={filename}
          onChange={(e) => setFilename(e.target.value)}
          placeholder="Filename"
          className="rounded-lg bg-neutral-950 px-3 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
        />
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as MaterialKind)}
          className="rounded-lg bg-neutral-950 px-3 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
          title="Document kind"
        >
          <option value="resume">Resume</option>
          <option value="cover_letter">Cover letter</option>
        </select>
        <input
          value={role}
          onChange={(e) => setRole(e.target.value)}
          placeholder="Role (optional)"
          className="rounded-lg bg-neutral-950 px-3 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
        />
        <input
          value={company}
          onChange={(e) => setCompany(e.target.value)}
          placeholder="Company (optional)"
          className="rounded-lg bg-neutral-950 px-3 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
        />
      </div>
      <input
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        placeholder="Notes (optional)"
        className="rounded-lg bg-neutral-950 px-3 py-1.5 text-sm text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
      />
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={14}
        className="w-full rounded-lg bg-neutral-950 p-3 font-mono text-xs leading-relaxed text-neutral-200 outline-none focus:ring-1 focus:ring-sky-500"
        placeholder="Document text — editable"
      />
      <div className="flex items-center gap-2">
        <button
          onClick={() => void save()}
          disabled={saving}
          className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
        <button
          onClick={() => void remove()}
          disabled={deleting}
          aria-label="Delete material"
          title={deleting ? 'Deleting…' : 'Delete material'}
          className="rounded-lg px-2 py-1.5 text-red-400 hover:bg-red-950 disabled:opacity-50"
        >
          <TrashIcon />
        </button>
        {saved && <span className="text-xs text-emerald-400">saved</span>}
        {error && <span className="text-xs text-red-400">{error}</span>}
      </div>
    </div>
  )
}
