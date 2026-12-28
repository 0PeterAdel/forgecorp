"""Built-in provider catalog and coding-agent registry for the ORX control plane.

Two provider categories exist:
- ``models``: chat / completion / reasoning providers.
- ``search``: web-search keys only, never routed for chat completions.

Every entry is pure data so the frontend and API can render the catalog without
hardcoding provider names.
"""

from __future__ import annotations

from typing import Any

PROVIDER_CATEGORIES = ("models", "search")
PROTOCOLS = ("openai", "anthropic", "gemini", "search")


def _entry(
    slug: str,
    name: str,
    category: str,
    protocol: str,
    default_base_url: str,
    auth_mode: str,
    *,
    badges: list[str] | None = None,
    key_hint: str = "",
    docs_url: str = "",
    env_vars: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "slug": slug,
        "name": name,
        "category": category,
        "protocol": protocol,
        "default_base_url": default_base_url,
        "auth_mode": auth_mode,
        "badges": list(badges or []),
        "key_hint": key_hint,
        "docs_url": docs_url,
        "env_vars": list(env_vars or ([key_hint] if key_hint else [])),
    }


PROVIDER_CATALOG: list[dict[str, Any]] = [
    # ------------------------------------------------------------- free / no-key
    _entry(
        "google-ai-studio", "Google AI Studio", "models", "gemini",
        "https://generativelanguage.googleapis.com/v1beta", "api_key",
        key_hint="GEMINI_API_KEY", docs_url="https://aistudio.google.com/apikey",
        env_vars=["GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_AI_STUDIO_API_KEY"],
    ),
    _entry(
        "groq", "Groq", "models", "openai", "https://api.groq.com/openai/v1", "api_key",
        key_hint="GROQ_API_KEY", docs_url="https://console.groq.com/keys",
    ),
    _entry(
        "cerebras", "Cerebras", "models", "openai", "https://api.cerebras.ai/v1", "api_key",
        key_hint="CEREBRAS_API_KEY", docs_url="https://cloud.cerebras.ai/",
    ),
    _entry(
        "nvidia-nim", "NVIDIA NIM", "models", "openai", "https://integrate.api.nvidia.com/v1", "api_key",
        key_hint="NVIDIA_API_KEY", docs_url="https://build.nvidia.com/",
        env_vars=["NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"],
    ),
    _entry(
        "mistral", "Mistral", "models", "openai", "https://api.mistral.ai/v1", "api_key",
        key_hint="MISTRAL_API_KEY", docs_url="https://console.mistral.ai/api-keys",
    ),
    _entry(
        "openrouter", "OpenRouter", "models", "openai", "https://openrouter.ai/api/v1", "api_key",
        key_hint="OPENROUTER_API_KEY", docs_url="https://openrouter.ai/keys",
    ),
    _entry(
        "cohere", "Cohere", "models", "openai", "https://api.cohere.ai/compatibility/v1", "api_key",
        key_hint="COHERE_API_KEY", docs_url="https://dashboard.cohere.com/api-keys",
    ),
    _entry(
        "cloudflare-workers-ai", "Cloudflare Workers AI", "models", "openai",
        "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1", "api_key",
        key_hint="CLOUDFLARE_API_TOKEN", docs_url="https://dash.cloudflare.com/profile/api-tokens",
        env_vars=["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_WORKERS_AI_API_KEY"],
    ),
    _entry(
        "zhipu", "Zhipu AI (Z.ai)", "models", "openai", "https://api.z.ai/api/paas/v4", "api_key",
        key_hint="ZHIPU_API_KEY", docs_url="https://docs.z.ai/",
        env_vars=["ZHIPU_API_KEY", "ZAI_API_KEY"],
    ),
    _entry(
        "ollama-cloud", "Ollama Cloud", "models", "openai", "https://ollama.com/v1", "api_key",
        key_hint="OLLAMA_API_KEY", docs_url="https://ollama.com/settings/keys",
    ),
    _entry(
        "pollinations", "Pollinations", "models", "openai", "https://text.pollinations.ai/openai", "api_key",
        badges=["free tier"], key_hint="POLLINATIONS_API_KEY", docs_url="https://pollinations.ai/",
    ),
    _entry(
        "huggingface-router", "HuggingFace Router", "models", "openai", "https://router.huggingface.co/v1", "api_key",
        key_hint="HF_TOKEN", docs_url="https://huggingface.co/settings/tokens",
        env_vars=["HF_TOKEN", "HUGGINGFACE_API_KEY"],
    ),
    _entry(
        "kilo-gateway", "Kilo Gateway", "models", "openai", "https://api.kilo.ai/api/gateway", "no_key",
        badges=["no key needed"], docs_url="https://kilo.ai/",
    ),
    _entry(
        "ovh-ai-endpoints", "OVH AI Endpoints", "models", "openai",
        "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1", "no_key",
        badges=["no key needed"], docs_url="https://endpoints.ai.cloud.ovh.net/",
    ),
    _entry(
        "opencode-zen", "OpenCode Zen", "models", "openai", "https://opencode.ai/zen/v1", "paid_only",
        badges=["paid models only"], key_hint="OPENCODE_ZEN_API_KEY", docs_url="https://opencode.ai/docs/zen/",
    ),
    _entry(
        "ai-horde", "AI Horde", "models", "openai", "https://aihorde.net/api/v2", "no_key",
        badges=["no key needed", "slow"], docs_url="https://aihorde.net/",
    ),
    _entry(
        "hal-x", "HAL-X", "models", "openai", "https://api.hal-x.ai/v1", "api_key",
        key_hint="HALX_API_KEY", docs_url="https://hal-x.ai/",
    ),
    _entry(
        "ai-sense", "AI SENSE", "models", "openai", "https://api.aisense.ai/v1", "api_key",
        key_hint="AI_SENSE_API_KEY", docs_url="https://aisense.ai/",
    ),
    _entry(
        "classifier-dev", "classifier.dev", "models", "openai", "https://api.classifier.dev/v1", "api_key",
        key_hint="CLASSIFIER_DEV_API_KEY", docs_url="https://classifier.dev/",
    ),
    _entry(
        "tanod", "Tanod", "models", "openai", "https://api.tanod.ai/v1", "api_key",
        key_hint="TANOD_API_KEY", docs_url="https://tanod.ai/",
    ),
    _entry(
        "freemodel", "FreeModel", "models", "openai", "https://api.freemodel.dev/v1", "api_key",
        key_hint="FREEMODEL_API_KEY", docs_url="https://freemodel.dev/",
    ),
    _entry(
        "llm7", "LLM7", "models", "openai", "https://api.llm7.io/v1", "api_key",
        badges=["free tier"], key_hint="LLM7_API_KEY", docs_url="https://api.llm7.io/",
    ),
    _entry(
        "siliconflow", "SiliconFlow", "models", "openai", "https://api.siliconflow.cn/v1", "api_key",
        key_hint="SILICONFLOW_API_KEY", docs_url="https://cloud.siliconflow.cn/",
    ),
    _entry(
        "requesty", "Requesty", "models", "openai", "https://router.requesty.ai/v1", "api_key",
        key_hint="REQUESTY_API_KEY", docs_url="https://requesty.ai/",
    ),
    # -------------------------------------------------------------- BYOK majors
    _entry(
        "openai", "OpenAI", "models", "openai", "https://api.openai.com/v1", "api_key",
        badges=["BYOK"], key_hint="OPENAI_API_KEY", docs_url="https://platform.openai.com/api-keys",
    ),
    _entry(
        "anthropic", "Anthropic", "models", "anthropic", "https://api.anthropic.com/v1", "api_key",
        badges=["BYOK"], key_hint="ANTHROPIC_API_KEY", docs_url="https://console.anthropic.com/settings/keys",
    ),
    _entry(
        "deepseek", "DeepSeek", "models", "openai", "https://api.deepseek.com/v1", "api_key",
        badges=["BYOK"], key_hint="DEEPSEEK_API_KEY", docs_url="https://platform.deepseek.com/api_keys",
    ),
    _entry(
        "xai", "xAI", "models", "openai", "https://api.x.ai/v1", "api_key",
        badges=["BYOK"], key_hint="XAI_API_KEY", docs_url="https://console.x.ai/",
    ),
    _entry(
        "together", "Together AI", "models", "openai", "https://api.together.xyz/v1", "api_key",
        badges=["BYOK"], key_hint="TOGETHER_API_KEY", docs_url="https://api.together.ai/settings/api-keys",
    ),
    _entry(
        "fireworks", "Fireworks AI", "models", "openai", "https://api.fireworks.ai/inference/v1", "api_key",
        badges=["BYOK"], key_hint="FIREWORKS_API_KEY", docs_url="https://fireworks.ai/account/api-keys",
    ),
    _entry(
        "perplexity", "Perplexity", "models", "openai", "https://api.perplexity.ai", "api_key",
        badges=["BYOK"], key_hint="PERPLEXITY_API_KEY", docs_url="https://www.perplexity.ai/settings/api",
    ),
    _entry(
        "local-ollama", "Local Ollama / LM Studio", "models", "openai",
        "http://127.0.0.1:11434/v1", "no_key",
        badges=["no key needed", "local"], docs_url="https://ollama.com/",
    ),
    _entry(
        "custom-openai", "Custom (OpenAI-compatible)", "models", "openai", "", "api_key",
        badges=["Custom"], docs_url="https://platform.openai.com/docs/api-reference",
    ),
    _entry(
        "custom-anthropic", "Custom (Anthropic-compatible)", "models", "anthropic", "", "api_key",
        badges=["Custom"], docs_url="https://docs.anthropic.com/en/api/messages",
    ),
    # ------------------------------------------------------------------- search
    _entry(
        "tavily", "Tavily", "search", "search", "https://api.tavily.com", "api_key",
        key_hint="TAVILY_API_KEY", docs_url="https://app.tavily.com/home",
    ),
    _entry(
        "exa", "Exa", "search", "search", "https://api.exa.ai", "api_key",
        key_hint="EXA_API_KEY", docs_url="https://dashboard.exa.ai/api-keys",
    ),
    _entry(
        "firecrawl", "Firecrawl", "search", "search", "https://api.firecrawl.dev", "api_key",
        key_hint="FIRECRAWL_API_KEY", docs_url="https://www.firecrawl.dev/app/api-keys",
    ),
    _entry(
        "linkup", "Linkup", "search", "search", "https://api.linkup.so", "api_key",
        key_hint="LINKUP_API_KEY", docs_url="https://app.linkup.so/",
    ),
    _entry(
        "parallel", "Parallel", "search", "search", "https://api.parallel.ai", "no_key",
        badges=["no key needed"], docs_url="https://parallel.ai/",
    ),
    _entry(
        "serpsearch", "SerpSearch", "search", "search", "https://serpsearch.ai/api", "api_key",
        key_hint="SERPSEARCH_API_KEY", docs_url="https://serpsearch.ai/",
    ),
    _entry(
        "keenable", "Keenable", "search", "search", "https://api.keenable.ai", "no_key",
        badges=["no key needed"], docs_url="https://keenable.ai/",
    ),
    _entry(
        "brave-search", "Brave Search", "search", "search", "https://api.search.brave.com", "api_key",
        key_hint="BRAVE_SEARCH_API_KEY", docs_url="https://api.search.brave.com/app/keys",
        env_vars=["BRAVE_SEARCH_API_KEY", "BRAVE_API_KEY"],
    ),
    _entry(
        "outcrawl", "Outcrawl", "search", "search", "https://api.outcrawl.com", "api_key",
        key_hint="OUTCRAWL_API_KEY", docs_url="https://outcrawl.com/",
    ),
    _entry(
        "tinyfish", "TinyFish", "search", "search", "https://api.tinyfish.ai", "api_key",
        key_hint="TINYFISH_API_KEY", docs_url="https://tinyfish.ai/",
    ),
]

CATALOG_BY_SLUG: dict[str, dict[str, Any]] = {item["slug"]: item for item in PROVIDER_CATALOG}
ENV_VAR_TO_SLUG: dict[str, str] = {}
for _item in PROVIDER_CATALOG:
    for _env in _item["env_vars"]:
        ENV_VAR_TO_SLUG[_env.upper()] = _item["slug"]

# Local upstream pool: kept for backward compatibility with the FreeLLMAPI-style
# upstream channel. It is presented as ORX's local model pool, never branded.
LOCAL_UPSTREAM_SLUG = "freellmapi"
LOCAL_UPSTREAM_ENTRY: dict[str, Any] = {
    "slug": LOCAL_UPSTREAM_SLUG,
    "name": "Local Model Pool",
    "category": "models",
    "protocol": "openai",
    "default_base_url": "http://127.0.0.1:3001/v1",
    "auth_mode": "api_key",
    "badges": ["local upstream"],
    "key_hint": "FREELLMAPI_API_KEY",
    "docs_url": "",
    "env_vars": ["FREELLMAPI_API_KEY"],
}

# Aliases accepted by the legacy /api/providers channel API.
LEGACY_PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google-ai-studio",
    "ollama": "local-ollama",
    "custom": "custom-openai",
}


def catalog_entry(slug: str) -> dict[str, Any] | None:
    if slug == LOCAL_UPSTREAM_SLUG:
        return LOCAL_UPSTREAM_ENTRY
    mapped = LEGACY_PROVIDER_ALIASES.get(slug, slug)
    return CATALOG_BY_SLUG.get(mapped)


def provider_name(slug: str) -> str:
    entry = catalog_entry(slug)
    return entry["name"] if entry else slug


def provider_category(slug: str) -> str:
    if slug.startswith("custom:"):
        return "models"
    entry = catalog_entry(slug)
    return entry["category"] if entry else "models"


def is_search_provider(slug: str) -> bool:
    return provider_category(slug) == "search"


def auth_mode_for(slug: str) -> str:
    entry = catalog_entry(slug)
    return entry["auth_mode"] if entry else "api_key"


def protocol_for(slug: str, override: str = "") -> str:
    if override in PROTOCOLS:
        return override
    entry = catalog_entry(slug)
    return entry["protocol"] if entry else "openai"


# ----------------------------------------------------------------- coding agents
# All 23 coding agents ORX can connect to, in display order.
CODING_AGENTS: list[dict[str, Any]] = [
    {"slug": "claude-code", "name": "Claude Code", "docs_url": "https://docs.anthropic.com/en/docs/claude-code",
     "web_search_supported": True, "ui": "ANTHROPIC_BASE_URL",
     "auto_command": "export ANTHROPIC_BASE_URL={anthropic_url} ANTHROPIC_API_KEY={api_key}\nclaude",
     "detect": ["claude-cli", "claude code", "claude-code"]},
    {"slug": "codex", "name": "Codex CLI", "docs_url": "https://github.com/openai/codex",
     "web_search_supported": True, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\ncodex",
     "detect": ["codex"]},
    {"slug": "cline", "name": "Cline", "docs_url": "https://docs.cline.bot/",
     "web_search_supported": True, "ui": "OpenAI Compatible",
     "auto_command": "code --install-extension saoudrizwan.claude-dev\n# Cline → API Provider: OpenAI Compatible\n# Base URL: {openai_url}\n# API Key: {api_key}",
     "detect": ["cline"]},
    {"slug": "continue", "name": "Continue", "docs_url": "https://docs.continue.dev/",
     "web_search_supported": True, "ui": "models.yaml",
     "auto_command": "continue\n# Add model: provider openai, apiBase {openai_url}, apiKey {api_key}",
     "detect": ["continue"]},
    {"slug": "aider", "name": "Aider", "docs_url": "https://aider.chat/docs/llms/openai-compat.html",
     "web_search_supported": False, "ui": "OPENAI_API_BASE",
     "auto_command": "export OPENAI_API_BASE={openai_url} OPENAI_API_KEY={api_key}\naider --model openai/{default_model}",
     "detect": ["aider"]},
    {"slug": "opencode", "name": "OpenCode", "docs_url": "https://opencode.ai/docs/",
     "web_search_supported": True, "ui": "opencode.json",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nopencode",
     "detect": ["opencode"]},
    {"slug": "goose", "name": "Goose", "docs_url": "https://block.github.io/goose/",
     "web_search_supported": True, "ui": "OPENAI_HOST",
     "auto_command": "export OPENAI_HOST={base_url} OPENAI_API_KEY={api_key}\ngoose session",
     "detect": ["goose"]},
    {"slug": "qwen-code", "name": "Qwen Code", "docs_url": "https://github.com/QwenLM/qwen-code",
     "web_search_supported": True, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nqwen",
     "detect": ["qwen-code", "qwen code"]},
    {"slug": "roo-code", "name": "Roo Code", "docs_url": "https://docs.roocode.com/",
     "web_search_supported": True, "ui": "OpenAI Compatible",
     "auto_command": "code --install-extension RooVeterinaryInc.roo-cline\n# Roo Code → API Provider: OpenAI Compatible\n# Base URL: {openai_url}\n# API Key: {api_key}",
     "detect": ["roo-code", "roo code"]},
    {"slug": "kilo-code", "name": "Kilo Code", "docs_url": "https://kilocode.ai/docs/",
     "web_search_supported": True, "ui": "OpenAI Compatible",
     "auto_command": "code --install-extension kilocode.Kilo-Code\n# Kilo Code → API Provider: OpenAI Compatible\n# Base URL: {openai_url}\n# API Key: {api_key}",
     "detect": ["kilo-code", "kilo code"]},
    {"slug": "crush", "name": "Crush", "docs_url": "https://github.com/charmbracelet/crush",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\ncrush",
     "detect": ["crush"]},
    {"slug": "deepseek-harness", "name": "DeepSeek Harness", "docs_url": "https://platform.deepseek.com/",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\ndeepseek",
     "detect": ["deepseek"]},
    {"slug": "mimo-code", "name": "MiMo Code", "docs_url": "https://github.com/XiaomiMiMo",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nmimo",
     "detect": ["mimo"]},
    {"slug": "atomcode", "name": "AtomCode", "docs_url": "https://atomcode.ai/",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\natomcode",
     "detect": ["atomcode"]},
    {"slug": "openclaw", "name": "OpenClaw", "docs_url": "https://openclaw.ai/",
     "web_search_supported": True, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nopenclaw",
     "detect": ["openclaw"]},
    {"slug": "hermes-agent", "name": "Hermes Agent", "docs_url": "https://github.com/Hermes-Agent",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nhermes",
     "detect": ["hermes"]},
    {"slug": "pi", "name": "Pi", "docs_url": "https://github.com/pi-ai/pi",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\npi",
     "detect": ["pi-cli", "pi agent"]},
    {"slug": "reasonix", "name": "Reasonix", "docs_url": "https://reasonix.ai/",
     "web_search_supported": True, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nreasonix",
     "detect": ["reasonix"]},
    {"slug": "zcode", "name": "ZCode", "docs_url": "https://zcode.dev/",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nzcode",
     "detect": ["zcode"]},
    {"slug": "zero", "name": "Zero", "docs_url": "https://zero.dev/",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\nzero",
     "detect": ["zero-cli"]},
    {"slug": "dyad", "name": "Dyad", "docs_url": "https://dyad.sh/docs",
     "web_search_supported": True, "ui": "OpenAI Compatible",
     "auto_command": "npx dyad\n# Settings → Provider: OpenAI Compatible\n# Base URL: {openai_url}\n# API Key: {api_key}",
     "detect": ["dyad"]},
    {"slug": "cursor", "name": "Cursor", "docs_url": "https://docs.cursor.com/settings/api-keys",
     "web_search_supported": True, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\n# Cursor → Settings → Models → Override OpenAI Base URL: {openai_url}",
     "detect": ["cursor"]},
    {"slug": "generic-openai", "name": "Generic OpenAI client", "docs_url": "https://platform.openai.com/docs/api-reference",
     "web_search_supported": False, "ui": "OPENAI_BASE_URL",
     "auto_command": "export OPENAI_BASE_URL={openai_url} OPENAI_API_KEY={api_key}\ncurl {openai_url}/chat/completions",
     "detect": ["openai-python", "openai-node", "litellm"]},
]

AGENT_BY_SLUG: dict[str, dict[str, Any]] = {item["slug"]: item for item in CODING_AGENTS}


def detect_agent_slug(headers: dict[str, str]) -> str:
    """Detect a known coding agent from request headers."""
    haystack = " ".join(
        str(headers.get(name) or "")
        for name in ("user-agent", "x-title", "http-referer", "x-orx-agent")
    ).lower()
    for agent in CODING_AGENTS:
        for needle in agent["detect"]:
            if needle in haystack:
                return agent["slug"]
    return "generic-openai"


def public_catalog_entry(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "slug": entry["slug"],
        "name": entry["name"],
        "category": entry["category"],
        "protocol": entry["protocol"],
        "default_base_url": entry["default_base_url"],
        "auth_mode": entry["auth_mode"],
        "badges": list(entry["badges"]),
        "key_hint": entry["key_hint"],
        "docs_url": entry["docs_url"],
        "is_custom": entry["slug"].startswith("custom-"),
    }
