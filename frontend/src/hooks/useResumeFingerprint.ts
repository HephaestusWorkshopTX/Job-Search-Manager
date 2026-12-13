import { useEffect, useState } from 'react'
import { api } from '../api'

/** Fingerprint of the currently-uploaded resume — the same hash the
 *  backend stamps into match analyses and tailored resumes. null while
 *  loading or when no resume is uploaded. */
export function useResumeFingerprint(): string | null {
  const [fp, setFp] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .getProfile()
      .then((p) => {
        if (live) setFp(p?.resume_fingerprint ?? null)
      })
      .catch(() => {
        // Non-fatal — stale hints simply stay hidden.
      })
    return () => {
      live = false
    }
  }, [])
  return fp
}

/** True when an LLM artifact was generated against a different resume
 *  than the one currently uploaded. Artifacts predating fingerprinting
 *  (undefined) count as stale — their resume version is unknown. */
export function resumeArtifactStale(
  artifactFp: string | null | undefined,
  currentFp: string | null,
): boolean {
  return currentFp != null && artifactFp !== currentFp
}
