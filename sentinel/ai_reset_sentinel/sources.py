from dataclasses import dataclass


# Public feeds and their redirect destinations. Match whole DNS labels only.
PUBLIC_HOSTS = (
    "github.com", "githubusercontent.com", "airesetalert.com", "geminireset.com",
    "status.openai.com", "status.claude.com", "status.anthropic.com",
    "blog.google", "hn.algolia.com",
)


@dataclass(frozen=True)
class Source:
    id: str
    provider: str
    url: str
    format: str = "xml"


SOURCES = (
    Source("airesetalert-codex", "codex", "https://airesetalert.com/en/", "html"),
    Source("airesetalert-antigravity", "antigravity", "https://airesetalert.com/en/gemini/", "html"),
    Source("airesetalert-claude", "claude", "https://airesetalert.com/en/claude-code/", "html"),
    Source("geminireset-rss", "antigravity", "https://geminireset.com/feed.xml"),
    Source("openai-status", "codex", "https://status.openai.com/history.atom"),
    Source("claude-status", "claude", "https://status.claude.com/history.atom"),
    Source("codex-releases", "codex", "https://github.com/openai/codex/releases.atom"),
    Source("claude-releases", "claude", "https://github.com/anthropics/claude-code/releases.atom"),
    Source("google-deepmind", "antigravity", "https://blog.google/technology/google-deepmind/rss/"),
    Source("google-ai", "antigravity", "https://blog.google/technology/ai/rss/"),
    *(Source(f"hn-{name}", name,
             f"https://hn.algolia.com/api/v1/search_by_date?query={name}+reset&tags=story&hitsPerPage=10",
             "json") for name in ("codex", "antigravity", "claude")),
)
