import { useState, type ImgHTMLAttributes } from "react";
import { monogram } from "./shared";

type LogoKind = "provider" | "agent";

const PROVIDER_EXT: Record<string, "svg" | "png"> = {
  "google-ai-studio": "svg",
  groq: "svg",
  cerebras: "svg",
  "nvidia-nim": "svg",
  mistral: "svg",
  openrouter: "svg",
  cohere: "svg",
  "cloudflare-workers-ai": "svg",
  zhipu: "svg",
  "ollama-cloud": "svg",
  pollinations: "svg",
  "huggingface-router": "svg",
  "kilo-gateway": "svg",
  "ovh-ai-endpoints": "svg",
  "opencode-zen": "svg",
  "ai-horde": "png",
  "hal-x": "png",
  "ai-sense": "svg",
  "classifier-dev": "svg",
  tanod: "svg",
  freemodel: "svg",
  llm7: "png",
  siliconflow: "svg",
  requesty: "png",
  openai: "svg",
  anthropic: "svg",
  deepseek: "svg",
  xai: "svg",
  together: "svg",
  fireworks: "svg",
  perplexity: "svg",
  "local-ollama": "svg",
  "custom-openai": "svg",
  "custom-anthropic": "svg",
  tavily: "svg",
  exa: "svg",
  firecrawl: "svg",
  linkup: "png",
  parallel: "svg",
  serpsearch: "svg",
  keenable: "png",
  "brave-search": "svg",
  outcrawl: "svg",
  tinyfish: "svg",
  freellmapi: "svg",
};

const AGENT_EXT: Record<string, "svg" | "png"> = {
  "claude-code": "svg",
  codex: "svg",
  cline: "svg",
  continue: "svg",
  aider: "svg",
  opencode: "svg",
  goose: "svg",
  "qwen-code": "svg",
  "roo-code": "svg",
  "kilo-code": "svg",
  crush: "png",
  "deepseek-harness": "svg",
  "mimo-code": "png",
  atomcode: "svg",
  openclaw: "svg",
  "hermes-agent": "svg",
  pi: "svg",
  reasonix: "svg",
  zcode: "svg",
  zero: "svg",
  dyad: "svg",
  cursor: "svg",
  windsurf: "svg",
  "generic-openai": "svg",
};

const APP_EXT: Record<string, "svg" | "png" | "ico"> = {
  airtable: "svg",
  asana: "svg",
  aws: "svg",
  box: "svg",
  "brave-search": "svg",
  calendly: "svg",
  clickup: "svg",
  cloudflare: "svg",
  confluence: "svg",
  context7: "png",
  datadog: "svg",
  discord: "svg",
  docker: "svg",
  dropbox: "svg",
  exa: "svg",
  figma: "svg",
  filesystem: "svg",
  firecrawl: "svg",
  github: "svg",
  gitlab: "svg",
  gmail: "svg",
  "google-calendar": "svg",
  "google-drive": "svg",
  "google-meet": "svg",
  "google-sheets": "svg",
  hubspot: "svg",
  huggingface: "svg",
  jira: "svg",
  kubernetes: "svg",
  linear: "svg",
  memory: "svg",
  mixpanel: "svg",
  mongodb: "svg",
  notion: "svg",
  onedrive: "svg",
  playwright: "svg",
  postgresql: "svg",
  posthog: "svg",
  puppeteer: "svg",
  redis: "svg",
  resend: "svg",
  salesforce: "svg",
  sendgrid: "ico",
  sentry: "svg",
  "sequential-thinking": "svg",
  shopify: "svg",
  slack: "png",
  sqlite: "svg",
  stripe: "svg",
  supabase: "svg",
  tavily: "svg",
  telegram: "svg",
  trello: "svg",
  twilio: "svg",
  vercel: "svg",
  zoom: "svg",
};

function categoryKey(category?: string): string {
  const text = (category || "").toLowerCase();
  if (text.includes("dev") || text.includes("git")) return "dev";
  if (text.includes("data") && text.includes("base")) return "db";
  if (text.includes("comm") || text.includes("chat") || text.includes("mail")) return "comm";
  if (text.includes("cloud") || text.includes("infra")) return "cloud";
  if (text.includes("design")) return "design";
  if (text.includes("crm") || text.includes("sales")) return "crm";
  if (text.includes("search") || text.includes("browser")) return "search";
  if (text.includes("analytic")) return "analytics";
  if (text.includes("ai")) return "ai";
  return "prod";
}

function resolveAppLogoSrc(slug: string, logoSlug?: string): string | null {
  const candidates = [logoSlug, slug].filter((s): s is string => Boolean(s));
  for (const key of candidates) {
    const appExt = APP_EXT[key];
    if (appExt) return `/logos/apps/${key}.${appExt}`;
  }
  for (const key of candidates) {
    const provExt = PROVIDER_EXT[key];
    if (provExt) return `/logos/providers/${key}.${provExt}`;
  }
  for (const key of candidates) {
    const agentExt = AGENT_EXT[key];
    if (agentExt) return `/logos/agents/${key}.${agentExt}`;
  }
  return null;
}

export function AppLogo({
  slug,
  logoSlug,
  name,
  category,
  size = 22,
  className = "",
}: {
  slug: string;
  logoSlug?: string;
  name: string;
  category?: string;
  size?: number;
  className?: string;
}) {
  const [broken, setBroken] = useState(false);
  const src = broken ? null : resolveAppLogoSrc(slug, logoSlug);
  const cat = categoryKey(category);

  if (!src) {
    return (
      <span
        className={`app-logo-badge app-logo-fallback ${className}`}
        data-cat={cat}
        data-brand-fallback={slug}
        aria-hidden="true"
      >
        {monogram(name)}
      </span>
    );
  }

  return (
    <span className={`app-logo-badge ${className}`} aria-hidden="true">
      <img
        src={src}
        alt=""
        aria-hidden="true"
        width={size}
        height={size}
        className="brand-logo brand-logo-app"
        loading="eager"
        decoding="async"
        draggable={false}
        data-brand-kind="app"
        data-brand-slug={slug}
        onError={() => setBroken(true)}
      />
    </span>
  );
}

export function BrandLogo({
  kind,
  slug,
  name,
  size = 24,
  className = "",
  decorative = false,
  ...rest
}: {
  kind: LogoKind;
  slug: string;
  name: string;
  size?: number;
  className?: string;
  decorative?: boolean;
} & Omit<ImgHTMLAttributes<HTMLImageElement>, "src" | "alt" | "width" | "height">) {
  const table = kind === "provider" ? PROVIDER_EXT : AGENT_EXT;
  const ext = table[slug] ?? "svg";
  const src = `/logos/${kind === "provider" ? "providers" : "agents"}/${slug}.${ext}`;
  return (
    <img
      src={src}
      alt={decorative ? "" : `${name} logo`}
      aria-hidden={decorative || undefined}
      width={size}
      height={size}
      className={`brand-logo brand-logo-${kind} ${className}`}
      loading="eager"
      decoding="async"
      draggable={false}
      data-brand-kind={kind}
      data-brand-slug={slug}
      {...rest}
    />
  );
}
