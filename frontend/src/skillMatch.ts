const norm = (s: string) => s.trim().toLowerCase().replace(/\s+/g, ' ')

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// Containment on alphanumeric boundaries — unlike \b this still works
// when the phrase ends in a symbol ("C++", "C#", "F#").
const containsPhrase = (haystack: string, needle: string) =>
  new RegExp(`(?<![a-z0-9])${escapeRe(needle)}(?![a-z0-9])`).test(haystack)

const tokens = (s: string) => s.match(/[a-z0-9+#]+/g) ?? []

// Filler words that shouldn't be required to appear verbatim — a saved
// phrase "experience with AWS" should still match a "AWS certification"
// requirement on the AWS token alone. Mirrors the backend's
// _PHRASE_STOPWORDS in requirements.py.
const STOP_TOKENS = new Set([
  'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'for', 'to', 'with',
  'plus', 'including', 'experience', 'experienced', 'proficiency',
  'proficient', 'knowledge', 'skill', 'skills', 'ability', 'strong',
  'working', 'work', 'have', 'has', 'required', 'requirement', 'must',
  'not', 'all', 'any', 'can', 'may', 'our', 'out', 'use', 'used',
  'using', 'its', 'who', 'how', 'you', 'your',
])

// Canonical spellings for equivalent skill terms — mirrors the
// backend's _TERM_ALIASES so both matchers agree.
const TERM_ALIASES: Record<string, string> = {
  js: 'javascript',
  ts: 'typescript',
  k8s: 'kubernetes',
  golang: 'go',
  csharp: 'c#',
  nodejs: 'node',
  postgresql: 'postgres',
  psql: 'postgres',
}

/** Normalize a token: alias expansion, then light depluralization —
 *  mirrors the backend's _canon_term. */
const canonTerm = (t: string): string => {
  const aliased = TERM_ALIASES[t] ?? t
  if (aliased.length > 4 && aliased.endsWith('ies')) return `${aliased.slice(0, -3)}y`
  if (aliased.length > 3 && aliased.endsWith('s') && !aliased.endsWith('ss')) {
    return aliased.slice(0, -1)
  }
  return aliased
}

/** Token equality, or a shared prefix when both are long enough —
 *  covers citizen/citizenship, manage/management without a stemmer.
 *  5+ chars on the shorter side so "data" can't claim "database". */
const tokenMatch = (a: string, b: string) =>
  a === b ||
  (Math.min(a.length, b.length) >= 5 && (a.startsWith(b) || b.startsWith(a)))

/** True when a saved skill phrase plausibly refers to the same thing as
 *  a requirement line: exact match, alphanumeric-boundary containment
 *  in either direction, or every meaningful token of the skill phrase
 *  matching a requirement token. Phrases under 3 chars only match
 *  exactly so "R", "C", or "Go" can't flag every requirement. */
export function skillMatchesRequirement(reqText: string, skill: string): boolean {
  const r = norm(reqText)
  const s = norm(skill)
  if (!r || !s) return false
  if (r === s) return true
  // Under 3 chars only exact-matches — unless it's an alias like "JS"
  // that canonicalizes to a real term ("javascript").
  if (s.length < 3 && !(s in TERM_ALIASES)) return false
  // Strip edge punctuation so "(AWS)" or "AWS," still boundary-match,
  // keeping +/# which are meaningful inside names (C++, C#, F#).
  const core = s.replace(/^[^a-z0-9+#]+|[^a-z0-9+#]+$/g, '')
  if (core.length >= 3 && (containsPhrase(r, core) || containsPhrase(s, r))) {
    return true
  }
  const reqTokens = tokens(r).map(canonTerm)
  const skillTokens = tokens(s)
    .filter((t) => !STOP_TOKENS.has(t))
    .map(canonTerm)
  return (
    skillTokens.length > 0 &&
    skillTokens.every((t) => reqTokens.some((rt) => tokenMatch(t, rt)))
  )
}

/** All saved skill phrases that match a requirement's text. */
export function matchingSkills(text: string, skills: string[]): string[] {
  return skills.filter((s) => skillMatchesRequirement(text, s))
}
