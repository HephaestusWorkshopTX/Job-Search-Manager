"""Text normalization helpers shared across services."""

import re

# Emoji & pictograph decoration: supplementary-plane emoji (U+1F000–
# U+1FAFF covers smileys, transport, regional indicators, symbols &
# pictographs), BMP dingbats/misc symbols (2600–27BF), technical
# symbols (2300–23FF), stars/arrows (2B00–2BFF), plus joiners and
# variation selectors that would otherwise be orphaned.
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF"
    "\u2B00-\u2BFF\uFE0F\u200D]"
)
_WS_RE = re.compile(r"\s+")
# Separators/punctuation left dangling at the edges after emoji removal.
_EDGE_JUNK_RE = re.compile(r"^[\s|•·・\-–—:;,.~*]+|[\s|•·・\-–—:;,.~*]+$")


def clean_title(title: str | None) -> str:
    """Strip emoji/symbol decoration and tidy a job title.

    "🚀 Senior Engineer | Remote 🌍" -> "Senior Engineer | Remote".
    Interior separators survive; only edge junk is trimmed.
    """
    if not title:
        return ""
    text = _EMOJI_RE.sub("", title)
    text = _WS_RE.sub(" ", text)
    return _EDGE_JUNK_RE.sub("", text).strip()
