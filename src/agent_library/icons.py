"""Icon keys for libraries and clients. Keys name files in ``web/vendor/icons/<key>.svg``."""
from __future__ import annotations

import re

# Provider id -> icon key. The order breaks ties between provider families (None = no icon).
PROVIDER_ICONS: dict[str, str | None] = {
    "claude": "claude", "cowork": "claude", "claude_code": "claudecode", "codex": "codex",
    "deepseek": "deepseek", "dsh": "deepseek", "kimi": "kimi", "kimi_desktop": "kimi",
    "gemini": "geminicli", "qwen": "qwen", "agent_library": None,
}

# Client icon key -> brand icon key: a library with sessions from several clients of one brand shows the brand.
BRAND_ICONS: dict[str, str] = {"claudecode": "claude"}

# Ordered (keyword, key); the first keyword found in a library name wins. Case-insensitive.
NAME_KEYWORDS: list[tuple[str, str]] = [
    ("claude code", "claudecode"), ("claude", "claude"), ("codex", "codex"),
    ("gemini cli", "geminicli"), ("gemini", "gemini"), ("antigravity", "antigravity"),
    ("deepseek", "deepseek"), ("kimi", "kimi"), ("moonshot", "kimi"), ("qwen", "qwen"), ("通义", "qwen"),
    ("cursor", "cursor"), ("windsurf", "windsurf"), ("copilot", "githubcopilot"), ("cline", "cline"),
    ("roocode", "roocode"), ("roo", "roocode"), ("trae", "trae"), ("kiro", "kiro"), ("opencode", "opencode"),
    ("amp", "amp"), ("codebuddy", "codebuddy"), ("qoder", "qoder"), ("cherry", "cherrystudio"),
    ("anthropic", "anthropic"), ("openai", "openai"), ("chatgpt", "openai"),
    ("doubao", "doubao"), ("豆包", "doubao"), ("zhipu", "zhipu"), ("智谱", "zhipu"), ("glm", "zhipu"),
    ("grok", "grok"), ("mistral", "mistral"), ("llama", "meta"), ("meta", "meta"),
    ("perplexity", "perplexity"), ("minimax", "minimax"), ("hunyuan", "hunyuan"), ("混元", "hunyuan"),
    ("wenxin", "wenxin"), ("文心", "wenxin"), ("ernie", "wenxin"),
    ("ollama", "ollama"), ("lm studio", "lmstudio"), ("lmstudio", "lmstudio"), ("openrouter", "openrouter"),
]


def _pattern(keyword: str) -> re.Pattern:
    # ASCII keywords must start a word ("ollama" is not "llama"); short ones must be whole words ("example" is not "amp").
    if not keyword.isascii():
        return re.compile(re.escape(keyword))
    end = r"(?![a-z0-9])" if len(keyword) <= 4 else ""
    return re.compile(r"(?<![a-z0-9])" + re.escape(keyword) + end)


_PATTERNS = [(_pattern(keyword), key) for keyword, key in NAME_KEYWORDS]


def provider_icon(provider: str) -> str | None:
    return PROVIDER_ICONS.get(provider)


def library_icon(provider_counts: dict[str, int], name: str) -> str | None:
    brands: dict[str, dict[str, int]] = {}  # brand key -> {client key: sessions}, in PROVIDER_ICONS order
    for provider, key in PROVIDER_ICONS.items():
        count = provider_counts.get(provider, 0)
        if key and count > 0:
            clients = brands.setdefault(BRAND_ICONS.get(key, key), {})
            clients[key] = clients.get(key, 0) + count
    if brands:
        brand = max(brands, key=lambda b: sum(brands[b].values()))  # max keeps the first of equal totals: PROVIDER_ICONS order
        return brand if len(brands[brand]) > 1 else next(iter(brands[brand]))
    lowered = (name or "").lower()
    for pattern, key in _PATTERNS:
        if pattern.search(lowered):
            return key
    return None
