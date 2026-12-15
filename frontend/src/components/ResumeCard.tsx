import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { ResumeInfo, UserProfile } from '../types'
import { TrashIcon } from './badges'
import { ResumeDocxPanel } from './ResumeDocxPanel'
import { ResumeFormatPanel } from './ResumeFormatPanel'

function timeAgo(iso: string): string {
  const seconds = Math.floor((Date.now() - new Date(iso).getTime()) / 1000)
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

export function ResumeCard({ onUploaded }: { onUploaded: (p: UserProfile) => void }) {
  const [info, setInfo] = useState<ResumeInfo | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [restoring, setRestoring] = useState(false)
  const [resumeTick, setResumeTick] = useState(0)
  const [showText, setShowText] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    api
      .getResume()
      .then(setInfo)
      .catch(() => setInfo(null))
      .finally(() => setLoaded(true))
  }, [])

  const upload = async (file: File) => {
    setUploading(true)
    setError(null)
    setNotice(null)
    try {
      const profile = await api.uploadResume(file)
      onUploaded(profile)
      setInfo(await api.getResume())
      setResumeTick((t) => t + 1)
      setNotice(`Uploaded ${file.name}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed')
    } finally {
      setUploading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const remove = async () => {
    if (!info?.filename) return
    if (!window.confirm(`Delete ${info.filename}? This removes the file and its extracted text.`)) {
      return
    }
    setDeleting(true)
    setError(null)
    setNotice(null)
    try {
      const profile = await api.deleteResume()
      onUploaded(profile)
      setInfo(await api.getResume())
      setShowText(false)
      setNotice('Resume deleted')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed')
    } finally {
      setDeleting(false)
    }
  }

  const restore = async () => {
    if (
      !window.confirm(
        'Restore the original uploaded version of the resume? The current file becomes the backup.',
      )
    ) {
      return
    }
    setRestoring(true)
    setError(null)
    setNotice(null)
    try {
      const profile = await api.restoreResumeBackup()
      onUploaded(profile)
      setInfo(await api.getResume())
      setResumeTick((t) => t + 1)
      setNotice('Original uploaded resume restored')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Restore failed')
    } finally {
      setRestoring(false)
    }
  }

  return (
    <div className="rounded-xl border border-neutral-800 bg-neutral-900/50 p-4">
      <h3 className="text-sm font-semibold">Resume</h3>
      {!loaded ? (
        <p className="mt-3 text-xs text-neutral-500">Loading…</p>
      ) : (
        <div className="mt-3 flex flex-col gap-3">
          {info?.filename ? (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <span className="text-neutral-200">{info.filename}</span>
              {info.uploaded_at && (
                <span className="text-xs text-neutral-500">uploaded {timeAgo(info.uploaded_at)}</span>
              )}
              <a
                href={api.resumeDownloadUrl()}
                className="text-xs text-sky-400 hover:text-sky-300"
                title="Download the uploaded resume file"
              >
                download
              </a>
              {info.filename.toLowerCase().endsWith('.docx') && (
                <>
                  <a
                    href={api.resumeBackupUrl()}
                    className="text-xs text-sky-400 hover:text-sky-300"
                    title="Download the backup of the previous version"
                  >
                    backup
                  </a>
                  <button
                    onClick={() => void restore()}
                    disabled={restoring || deleting || uploading}
                    className="text-xs text-amber-400 hover:text-amber-300 disabled:opacity-50"
                    title="Restore the original uploaded version"
                  >
                    {restoring ? 'Restoring…' : 'restore original'}
                  </button>
                </>
              )}
              {info.text && (
                <button
                  onClick={() => setShowText((v) => !v)}
                  className="text-xs text-sky-400 hover:text-sky-300"
                >
                  {showText ? 'hide text' : 'view extracted text'}
                </button>
              )}
              <button
                onClick={() => void remove()}
                disabled={deleting || uploading}
                aria-label="Delete resume"
                title={deleting ? 'Deleting…' : 'Delete resume'}
                className="rounded px-1.5 py-0.5 text-red-400 hover:bg-neutral-800 hover:text-red-300 disabled:opacity-50"
              >
                <TrashIcon />
              </button>
            </div>
          ) : (
            <p className="text-sm text-neutral-400">No resume uploaded yet.</p>
          )}
          {showText && info?.text && (
            <pre className="max-h-96 overflow-y-auto whitespace-pre-wrap rounded-lg bg-neutral-950 p-3 text-xs text-neutral-300">
              {info.text}
            </pre>
          )}
          <div className="flex items-center gap-3">
            <input
              ref={fileRef}
              type="file"
              accept=".pdf,.docx,.txt,.md"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0]
                if (file) void upload(file)
              }}
            />
            <button
              onClick={() => fileRef.current?.click()}
              disabled={uploading}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-medium hover:bg-sky-500 disabled:opacity-50"
            >
              {uploading ? 'Uploading…' : info?.filename ? 'Replace resume' : 'Upload resume'}
            </button>
            <span className="text-xs text-neutral-500">
              .pdf, .docx, .txt, .md — max 10 MB. Upload .docx to enable
              formatted resume exports.
            </span>
            {notice && <span className="text-xs text-emerald-400">{notice}</span>}
            {error && <span className="text-xs text-red-400">{error}</span>}
          </div>
          {info?.filename?.toLowerCase().endsWith('.docx') && (
            <>
              <ResumeDocxPanel
                onChanged={onUploaded}
                reloadKey={resumeTick}
              />
              <ResumeFormatPanel onApplied={() => setResumeTick((t) => t + 1)} />
            </>
          )}
        </div>
      )}
    </div>
  )
}
