import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import {
  CheckCircle2,
  KeyRound,
  Plus,
  RefreshCw,
  Search,
  Star,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { searchMcpTools } from "../../api";
import type { CatalogAppItem, IntegrationCatalogResponse } from "../../types";
import { AppLogo } from "../providers/BrandLogo";

interface ToolSearchHit {
  server_id: number;
  server_name: string;
  name: string;
  description: string;
  score: number;
  inputSchema: Record<string, unknown>;
}

const nf = new Intl.NumberFormat("en-US");

function schemaFields(schema: Record<string, unknown> | undefined): string[] {
  if (!schema) return [];
  const properties = schema.properties;
  if (properties && typeof properties === "object") return Object.keys(properties as Record<string, unknown>);
  return [];
}

function isOneClick(app: CatalogAppItem): boolean {
  if (app.auth_type !== "none") return false;
  const required = (app.auth_fields ?? []).filter((field) => field.required !== false);
  return required.length === 0;
}

export function CatalogHubTab({
  catalog,
  items,
  loading,
  loadingMore,
  query,
  category,
  kind,
  onQueryChange,
  onCategoryChange,
  onKindChange,
  onLoadMore,
  onOpenConnect,
  onQuickConnect,
  onDisconnect,
  busy,
  onFlash,
}: {
  catalog: IntegrationCatalogResponse | null;
  items: CatalogAppItem[];
  loading: boolean;
  loadingMore: boolean;
  query: string;
  category: string;
  kind: string;
  onQueryChange: (value: string) => void;
  onCategoryChange: (value: string) => void;
  onKindChange: (value: string) => void;
  onLoadMore: () => void;
  onOpenConnect: (app: CatalogAppItem) => void;
  onQuickConnect: (app: CatalogAppItem) => Promise<void>;
  onDisconnect: (app: CatalogAppItem) => Promise<void>;
  busy: Record<string, boolean>;
  onFlash: (tone: "ok" | "warn" | "bad" | "info", text: string) => void;
}) {
  const [inputValue, setInputValue] = useState(query);
  const [toolQuery, setToolQuery] = useState("");
  const [toolHits, setToolHits] = useState<ToolSearchHit[] | null>(null);
  const [toolMeta, setToolMeta] = useState<{ matched: number; total: number } | null>(null);
  const [searchingTools, setSearchingTools] = useState(false);

  useEffect(() => {
    setInputValue(query);
  }, [query]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (inputValue !== query) onQueryChange(inputValue);
    }, 140);
    return () => window.clearTimeout(timer);
  }, [inputValue, query, onQueryChange]);

  const total = catalog?.total ?? 0;
  const counts = catalog?.counts;
  const categories = catalog?.categories_with_counts ?? [];
  const hasMore = Boolean(catalog?.has_more);

  const kindOptions = [
    { key: "all", label: "All", count: counts?.all },
    { key: "mcp", label: "MCP", count: counts?.mcp },
    { key: "rest", label: "REST API", count: counts?.rest },
    { key: "nokey", label: "No Key", count: counts?.no_key },
  ];

  async function handleToolSearch() {
    setSearchingTools(true);
    try {
      const result = await searchMcpTools(toolQuery.trim(), 10);
      setToolHits(result.tools);
      setToolMeta({ matched: result.matched, total: result.total_tools });
    } catch (err) {
      onFlash("bad", err instanceof Error ? err.message : String(err));
    } finally {
      setSearchingTools(false);
    }
  }

  return (
    <motion.section
      key="hub"
      role="tabpanel"
      aria-label="Apps and MCP Hub"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -6, transition: { duration: 0.12 } }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      className="int-panel"
    >
      <div className="catalog-toolbar">
        <div className="catalog-search-row">
          <div className="prov-search catalog-search">
            <Search size={14} strokeWidth={1.9} />
            <input
              className="input"
              aria-label="Search apps and MCP servers"
              placeholder="Search 1,000+ apps & MCP servers…"
              value={inputValue}
              onChange={(event) => setInputValue(event.target.value)}
            />
            {inputValue && (
              <button
                type="button"
                className="icon-btn catalog-clear-btn"
                aria-label="Clear search"
                onClick={() => {
                  setInputValue("");
                  onQueryChange("");
                }}
              >
                <X size={13} strokeWidth={2} />
              </button>
            )}
          </div>
          <span className="muted tiny catalog-result-count tabular" data-catalog-count>
            {loading ? "Searching…" : `Showing ${nf.format(items.length)} of ${nf.format(total)}`}
          </span>
        </div>

        <div className="catalog-kind-pills" role="group" aria-label="Filter by protocol">
          {kindOptions.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className={`filter-chip ${kind === opt.key ? "active" : ""}`}
              aria-pressed={kind === opt.key}
              data-kind-filter={opt.key}
              onClick={() => onKindChange(opt.key)}
            >
              {opt.label}
              {opt.count !== undefined && (
                <span className="filter-count tabular">{nf.format(opt.count)}</span>
              )}
            </button>
          ))}
        </div>

        <div className="cat-pill-bar" role="group" aria-label="Filter by category">
          <button
            type="button"
            className={`filter-chip cat-pill ${category === "all" ? "active" : ""}`}
            aria-pressed={category === "all"}
            data-category-pill="all"
            onClick={() => onCategoryChange("all")}
          >
            All <span className="filter-count tabular">{nf.format(counts?.all ?? 0)}</span>
          </button>
          <button
            type="button"
            className={`filter-chip cat-pill ${category === "featured" ? "active" : ""}`}
            aria-pressed={category === "featured"}
            data-category-pill="featured"
            onClick={() => onCategoryChange("featured")}
          >
            <Star size={11} strokeWidth={2} /> Featured{" "}
            <span className="filter-count tabular">{nf.format(counts?.featured ?? 0)}</span>
          </button>
          {categories.map((entry) => (
            <button
              key={entry.category}
              type="button"
              className={`filter-chip cat-pill ${category === entry.category ? "active" : ""}`}
              aria-pressed={category === entry.category}
              data-category-pill={entry.category}
              onClick={() => onCategoryChange(entry.category)}
            >
              {entry.category}{" "}
              <span className="filter-count tabular">{nf.format(entry.count)}</span>
            </button>
          ))}
        </div>
      </div>

      {items.length === 0 && !loading && (
        <div className="glass panel-card empty-card">
          No apps matched your search. Try clearing the search or choosing another category.
        </div>
      )}

      <div className="catalog-grid" data-catalog-grid>
        {items.map((item) => {
          const isMcp = item.kind === "mcp_http" || item.kind === "mcp_stdio";
          const connected = Boolean(item.installed);
          const oneClick = isOneClick(item);
          const busyKey = `quick-${item.slug}`;
          return (
            <article
              key={item.slug}
              className={`glass panel-card catalog-card ${connected ? "installed" : ""}`}
              data-connector={item.slug}
            >
              <div className="catalog-head">
                <AppLogo
                  slug={item.slug}
                  logoSlug={item.logo_slug}
                  name={item.name}
                  category={item.category}
                  size={22}
                />
                <div className="catalog-title">
                  <strong title={item.name}>{item.name}</strong>
                  <div className="catalog-chips">
                    <span className={`meta-chip ${isMcp ? "accent" : ""}`}>
                      {isMcp ? "MCP" : "REST"}
                    </span>
                    {item.auth_type === "none" && (
                      <span className="meta-chip ok">No key</span>
                    )}
                    {connected && (
                      <span className="meta-chip ok installed-badge">
                        <CheckCircle2 size={10} strokeWidth={2.2} /> Connected
                      </span>
                    )}
                    {item.tools_preview.length > 0 && (
                      <span className="meta-chip mono tabular">
                        {item.tools_preview.length}t
                      </span>
                    )}
                  </div>
                </div>
              </div>
              <p className="muted small catalog-desc" title={item.description}>
                {item.description || `${item.category} integration ready to connect on /mcp.`}
              </p>
              <div className="catalog-actions">
                {connected ? (
                  <>
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => onOpenConnect(item)}
                    >
                      <KeyRound size={12} strokeWidth={1.9} /> Configure
                    </button>
                    <button
                      type="button"
                      className="btn sm danger"
                      disabled={Boolean(busy[`conn-del-${item.slug}`])}
                      onClick={() => void onDisconnect(item)}
                    >
                      <Trash2 size={12} strokeWidth={1.9} /> Disconnect
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className="btn sm primary catalog-connect-btn"
                    disabled={Boolean(busy[busyKey])}
                    onClick={() => {
                      if (oneClick) void onQuickConnect(item);
                      else onOpenConnect(item);
                    }}
                  >
                    {busy[busyKey] ? (
                      <RefreshCw size={12} strokeWidth={2} className="spin" />
                    ) : (
                      <Plus size={13} strokeWidth={2.1} />
                    )}
                    {busy[busyKey] ? "Connecting…" : "Connect"}
                  </button>
                )}
              </div>
            </article>
          );
        })}
      </div>

      {hasMore && (
        <div className="catalog-load-more">
          <button
            type="button"
            className="btn ghost load-more-btn"
            disabled={loadingMore}
            onClick={onLoadMore}
          >
            {loadingMore ? (
              <>
                <RefreshCw size={13} strokeWidth={1.9} className="spin" /> Loading…
              </>
            ) : (
              `Load more (${nf.format(Math.max(0, total - items.length))} remaining)`
            )}
          </button>
        </div>
      )}

      <div className="glass panel-card tool-search-card">
        <div className="section-head tight">
          <h2><Wrench size={15} strokeWidth={1.9} /> Progressive tool search</h2>
          <span className="muted tiny">Load only matching tool schemas on demand</span>
        </div>
        <div className="skill-install-row">
          <input
            className="input"
            aria-label="Search MCP tools"
            placeholder="Search tools, e.g. issue, mail, lease, memory"
            value={toolQuery}
            onChange={(event) => setToolQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void handleToolSearch();
              }
            }}
          />
          <button
            type="button"
            className="btn"
            onClick={() => void handleToolSearch()}
            disabled={searchingTools}
          >
            <Search size={13} strokeWidth={1.9} /> {searchingTools ? "Searching…" : "Search"}
          </button>
        </div>
        {toolMeta && (
          <p className="muted tiny tool-search-meta tabular">
            {toolMeta.matched} matched of {toolMeta.total} exposed tools.
          </p>
        )}
        {toolHits && toolHits.length > 0 && (
          <div className="tool-hit-list">
            {toolHits.map((hit) => (
              <div key={`${hit.server_id}-${hit.name}`} className="tool-hit">
                <div className="tool-hit-head">
                  <strong className="mono">{hit.name}</strong>
                  <span className="meta-chip mono">{hit.server_name}</span>
                  <span className="field-chips">
                    {schemaFields(hit.inputSchema).map((field) => (
                      <span key={field} className="meta-chip mono">{field}</span>
                    ))}
                  </span>
                </div>
                <p className="muted tiny">{hit.description}</p>
              </div>
            ))}
          </div>
        )}
        {toolHits && toolHits.length === 0 && (
          <p className="empty-note">No tools matched that query.</p>
        )}
      </div>
    </motion.section>
  );
}
