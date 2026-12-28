import type { ImgHTMLAttributes } from "react";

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
  "generic-openai": "svg",
};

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
