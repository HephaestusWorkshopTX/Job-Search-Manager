const norm = (s: string) => s.trim().toLowerCase().replace(/\s+/g, ' ')

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// Containment on alphanumeric boundaries — unlike \b this still works
// when the phrase ends in a symbol ("C++", "C#", "F#").
const containsPhrase = (haystack: string, needle: string) =>
  new RegExp(`(?<![a-z0-9])${escapeRe(needle)}(?![a-z0-9])`).test(haystack)

const tokens = (s: string) => s.match(/[a-z0-9+#]+/g) ?? []

// Filler words that shouldn't be required to appear verbatim — a saved
// phrase "experience with AWS" should still match a "AWS certification"
// requirement on the AWS token alone.
const STOP_TOKENS = new Set([
  'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'for', 'to', 'with',
  'plus', 'including', 'experience', 'experienced', 'proficiency',
  'proficient', 'knowledge', 'skill', 'skills', 'ability', 'strong',
  'working', 'work', 'have', 'has', 'required', 'requirement', 'must',
])

/** Token equality, or a shared prefix when both are long enough —
 *  covers citizen/citizenship, manage/management without a stemmer. */
const tokenMatch = (a: string, b: string) =>
  a === b ||
  (Math.min(a.length, b.length) >= 4 && (a.startsWith(b) || b.startsWith(a)))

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
  if (s.length < 3) return false
  // Strip edge punctuation so "(AWS)" or "AWS," still boundary-match,
  // keeping +/# which are meaningful inside names (C++, C#, F#).
  const core = s.replace(/^[^a-z0-9+#]+|[^a-z0-9+#]+$/g, '')
  if (core.length >= 3 && (containsPhrase(r, core) || containsPhrase(s, r))) {
    return true
  }
  const reqTokens = tokens(r)
  const skillTokens = tokens(s).filter((t) => !STOP_TOKENS.has(t))
  return (
    skillTokens.length > 0 &&
    skillTokens.every((t) => reqTokens.some((rt) => tokenMatch(t, rt)))
  )
}

/** All saved skill phrases that match a requirement's text. */
export function matchingSkills(text: string, skills: string[]): string[] {
  return skills.filter((s) => skillMatchesRequirement(text, s))
}
