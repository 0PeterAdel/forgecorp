"""Multi-source open-source app & MCP catalog aggregator and deduplicator.

Sources:
1. Official MCP Registry (paginated JSON) — stdio/HTTP MCP servers.
2. ACI.dev open-source app definitions (aipotheosis-labs/aci, Apache-2.0) — rest_spec JSON.
3. Activepieces open-source pieces (activepieces/activepieces, MIT) — app metadata.
4. Curated developer & productivity apps with exact auth fields and bundled logos.

The generated ``data/catalog_seed.json`` ships with ORX so the catalog works fully offline.
``sync_catalog`` can refresh from the network and falls back to the bundled snapshot.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from forgecorp.integrations import catalog

SEED_PATH = Path(__file__).resolve().parent / "data" / "catalog_seed.json"
USER_AGENT = "orx-catalog-sync/1.0"
MCP_REGISTRY_URL = "https://registry.modelcontextprotocol.io/v0/servers"
GITHUB_API = "https://api.github.com"


def _field(key: str, label: str, *, placeholder: str = "", help_url: str = "", required: bool = True) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "placeholder": placeholder or f"Paste {label.lower()}",
        "required": required,
        "secret": True,
        "help_url": help_url,
    }


def _tools(names: list[str]) -> list[dict[str, Any]]:
    return [
        {"name": name, "description": name.replace("_", " ").capitalize(), "inputSchema": {"type": "object", "properties": {}}}
        for name in names
    ]


def _mcp(
    slug: str, name: str, category: str, description: str, *,
    command: str = "npx", args: list[str] | None = None, url: str = "",
    auth_type: str = "none", fields: list[dict[str, Any]] | None = None,
    tools: list[str] | None = None, docs: str = "", homepage: str = "",
    featured: bool = False, rank: int = 100, env_keys: list[str] | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {"url": url} if url else {"command": command, "args": args or []}
    if env_keys:
        config["env_fields"] = env_keys
    return {
        "slug": slug, "name": name, "category": category, "description": description,
        "kind": "mcp_http" if url else "mcp_stdio", "auth_type": auth_type,
        "auth_fields": fields or [], "transport_config": config,
        "tools_preview": _tools(tools or []), "source_tags": ["curated"],
        "logo_slug": slug, "homepage_url": homepage or docs, "docs_url": docs,
        "featured": featured, "popularity_rank": rank,
    }


def _rest(
    slug: str, name: str, category: str, description: str, base_url: str, endpoints: list[dict[str, Any]], *,
    auth_type: str = "api_key", fields: list[dict[str, Any]] | None = None,
    docs: str = "", homepage: str = "", featured: bool = False, rank: int = 100,
) -> dict[str, Any]:
    return {
        "slug": slug, "name": name, "category": category, "description": description,
        "kind": "rest_spec", "auth_type": auth_type, "auth_fields": fields or [],
        "transport_config": {"base_url": base_url, "endpoints": endpoints},
        "tools_preview": [
            {"name": ep["name"], "description": ep.get("description", ""), "inputSchema": ep.get("inputSchema", {"type": "object", "properties": {}})}
            for ep in endpoints
        ],
        "source_tags": ["curated"], "logo_slug": slug,
        "homepage_url": homepage or base_url, "docs_url": docs,
        "featured": featured, "popularity_rank": rank,
    }


def curated_apps() -> list[dict[str, Any]]:
    """Core developer, productivity, and infrastructure apps with exact auth metadata."""
    gh = [_field("GITHUB_PERSONAL_ACCESS_TOKEN", "GitHub personal access token", placeholder="ghp_...", help_url="https://github.com/settings/tokens")]
    gitlab = [_field("GITLAB_PERSONAL_ACCESS_TOKEN", "GitLab access token", placeholder="glpat-...", help_url="https://gitlab.com/-/user_settings/personal_access_tokens")]
    linear = [_field("LINEAR_API_KEY", "Linear API key", placeholder="lin_api_...", help_url="https://linear.app/settings/api")]
    jira = [
        _field("JIRA_URL", "Jira base URL", placeholder="https://your-domain.atlassian.net", required=True),
        _field("JIRA_EMAIL", "Atlassian account email", placeholder="you@example.com", required=True),
        _field("JIRA_API_TOKEN", "Jira API token", help_url="https://id.atlassian.com/manage-profile/security/api-tokens"),
    ]
    notion = [_field("NOTION_TOKEN", "Notion integration token", placeholder="ntn_...", help_url="https://www.notion.so/my-integrations")]
    slack = [_field("SLACK_BOT_TOKEN", "Slack bot token", placeholder="xoxb-...", help_url="https://api.slack.com/apps")]
    discord = [_field("DISCORD_BOT_TOKEN", "Discord bot token", help_url="https://discord.com/developers/applications")]
    telegram = [_field("TELEGRAM_BOT_TOKEN", "Telegram bot token", help_url="https://t.me/BotFather")]
    google_oauth = [_field("GOOGLE_OAUTH_ACCESS_TOKEN", "Google OAuth access token", help_url="https://developers.google.com/oauthplayground")]
    figma = [_field("FIGMA_ACCESS_TOKEN", "Figma personal access token", placeholder="figd_...", help_url="https://www.figma.com/developers/api#access-tokens")]
    supabase = [
        _field("SUPABASE_URL", "Supabase project URL", placeholder="https://xyz.supabase.co", required=True),
        _field("SUPABASE_SERVICE_KEY", "Supabase service role key", placeholder="eyJ..."),
    ]
    generic_db = lambda key, label, ph: [_field(key, label, placeholder=ph)]
    cloudflare = [
        _field("CLOUDFLARE_API_TOKEN", "Cloudflare API token", help_url="https://dash.cloudflare.com/profile/api-tokens"),
        _field("CLOUDFLARE_ACCOUNT_ID", "Cloudflare account ID", required=True),
    ]
    aws = [
        _field("AWS_ACCESS_KEY_ID", "AWS access key ID"),
        _field("AWS_SECRET_ACCESS_KEY", "AWS secret access key"),
        _field("AWS_REGION", "AWS region", placeholder="us-east-1", required=False),
    ]
    docker = [_field("DOCKER_HOST", "Docker daemon socket or host", placeholder="unix:///var/run/docker.sock", required=False)]
    kube = [_field("KUBECONFIG", "Kubeconfig path or token", placeholder="~/.kube/config")]
    sentry = [_field("SENTRY_AUTH_TOKEN", "Sentry auth token", help_url="https://sentry.io/settings/account/api/auth-tokens/")]
    datadog = [
        _field("DD_API_KEY", "Datadog API key"),
        _field("DD_APPLICATION_KEY", "Datadog application key"),
    ]
    stripe = [_field("STRIPE_SECRET_KEY", "Stripe secret key", placeholder="sk_live_...", help_url="https://dashboard.stripe.com/apikeys")]
    shopify = [
        _field("SHOPIFY_STORE_DOMAIN", "Shopify store domain", placeholder="your-store.myshopify.com", required=True),
        _field("SHOPIFY_ACCESS_TOKEN", "Shopify admin API access token", placeholder="shpat_..."),
    ]
    hubspot = [_field("HUBSPOT_PRIVATE_APP_TOKEN", "HubSpot private app token", placeholder="pat-...", help_url="https://developers.hubspot.com/docs/api/private-apps")]
    salesforce = [
        _field("SALESFORCE_INSTANCE_URL", "Salesforce instance URL", placeholder="https://your-org.my.salesforce.com", required=True),
        _field("SALESFORCE_ACCESS_TOKEN", "Salesforce access token"),
    ]
    airtable = [_field("AIRTABLE_API_KEY", "Airtable personal access token", placeholder="pat...", help_url="https://airtable.com/create/tokens")]
    asana = [_field("ASANA_ACCESS_TOKEN", "Asana access token", help_url="https://app.asana.com/0/my-apps")]
    trello = [
        _field("TRELLO_API_KEY", "Trello API key"),
        _field("TRELLO_TOKEN", "Trello token"),
    ]
    clickup = [_field("CLICKUP_API_TOKEN", "ClickUp API token", placeholder="pk_...", help_url="https://app.clickup.com/settings/apps")]
    confluence = [
        _field("CONFLUENCE_URL", "Confluence base URL", placeholder="https://your-domain.atlassian.net/wiki", required=True),
        _field("CONFLUENCE_EMAIL", "Atlassian account email", required=True),
        _field("CONFLUENCE_API_TOKEN", "Confluence API token"),
    ]
    brave = [_field("BRAVE_API_KEY", "Brave Search API key", help_url="https://brave.com/search/api/")]
    tavily = [_field("TAVILY_API_KEY", "Tavily API key", placeholder="tvly-...", help_url="https://app.tavily.com/home")]
    exa = [_field("EXA_API_KEY", "Exa API key", help_url="https://dashboard.exa.ai/api-keys")]
    firecrawl = [_field("FIRECRAWL_API_KEY", "Firecrawl API key", placeholder="fc-...", help_url="https://www.firecrawl.dev/app/api-keys")]
    context7 = [_field("CONTEXT7_API_KEY", "Context7 API key", required=False, help_url="https://context7.com/dashboard")]
    hf = [_field("HF_TOKEN", "Hugging Face access token", placeholder="hf_...", help_url="https://huggingface.co/settings/tokens")]
    twilio = [
        _field("TWILIO_ACCOUNT_SID", "Twilio account SID", placeholder="AC..."),
        _field("TWILIO_AUTH_TOKEN", "Twilio auth token"),
        _field("TWILIO_PHONE_NUMBER", "Twilio phone number", placeholder="+15550000000", required=False),
    ]
    resend = [_field("RESEND_API_KEY", "Resend API key", placeholder="re_...", help_url="https://resend.com/api-keys")]
    sendgrid = [_field("SENDGRID_API_KEY", "SendGrid API key", placeholder="SG....", help_url="https://app.sendgrid.com/settings/api_keys")]
    posthog = [
        _field("POSTHOG_API_KEY", "PostHog project API key", placeholder="phc_..."),
        _field("POSTHOG_HOST", "PostHog host", placeholder="https://us.posthog.com", required=False),
    ]
    mixpanel = [_field("MIXPANEL_SERVICE_ACCOUNT_SECRET", "Mixpanel service account secret", help_url="https://developer.mixpanel.com/reference/service-accounts")]
    zoom = [
        _field("ZOOM_ACCOUNT_ID", "Zoom account ID"),
        _field("ZOOM_CLIENT_ID", "Zoom client ID"),
        _field("ZOOM_CLIENT_SECRET", "Zoom client secret"),
    ]
    calendly = [_field("CALENDLY_ACCESS_TOKEN", "Calendly personal access token", help_url="https://calendly.com/integrations/api_webhooks")]
    dropbox = [_field("DROPBOX_ACCESS_TOKEN", "Dropbox access token", help_url="https://www.dropbox.com/developers/apps")]
    box = [_field("BOX_ACCESS_TOKEN", "Box access token", help_url="https://app.box.com/developers/console")]
    onedrive = [_field("MICROSOFT_GRAPH_ACCESS_TOKEN", "Microsoft Graph access token")]
    posts = [
        _mcp("github", "GitHub", "Dev & Git", "Repositories, issues, pull requests, and code search via GitHub's official MCP server.",
             url="https://api.githubcopilot.com/mcp/", auth_type="bearer", fields=gh,
             tools=["search_repositories", "get_file_contents", "create_issue", "create_pull_request", "list_commits"],
             docs="https://docs.github.com/en/rest", homepage="https://github.com", featured=True, rank=1),
        _rest("gitlab", "GitLab", "Dev & Git", "Projects, merge requests, issues, and pipelines from GitLab.",
              "https://gitlab.com/api/v4", [{"name": "list_projects", "method": "GET", "path": "/projects", "description": "List projects"}, {"name": "list_merge_requests", "method": "GET", "path": "/merge_requests", "description": "List merge requests"}],
              auth_type="bearer", fields=gitlab, docs="https://docs.gitlab.com/ee/api/", homepage="https://gitlab.com", featured=True, rank=2),
        _mcp("linear", "Linear", "Dev & Git", "Track issues, projects, and cycles from your Linear workspace.", args=["-y", "@tacticlaunch/mcp-linear"], auth_type="api_key", fields=linear, tools=["list_issues", "create_issue", "update_issue", "list_projects"], docs="https://linear.app/docs", homepage="https://linear.app", featured=True, rank=3, env_keys=["LINEAR_API_KEY"]),
        _rest("jira", "Jira", "Dev & Git", "Manage Jira issues, boards, sprints, and projects.", "https://your-domain.atlassian.net/rest/api/3",
              [{"name": "search_issues", "method": "GET", "path": "/search", "description": "Search Jira issues using JQL"}, {"name": "create_issue", "method": "POST", "path": "/issue", "description": "Create a Jira issue"}, {"name": "get_issue", "method": "GET", "path": "/issue/{issueKey}", "description": "Get one issue"}],
              auth_type="api_key", fields=jira, docs="https://developer.atlassian.com/cloud/jira/platform/rest/v3/", featured=True, rank=4),
        _mcp("notion", "Notion", "Productivity", "Search pages, read databases, and append structured notes.", args=["-y", "@notionhq/notion-mcp-server"], auth_type="api_key", fields=notion, tools=["search", "get_page", "create_page", "query_database"], docs="https://developers.notion.com/", homepage="https://notion.so", featured=True, rank=5, env_keys=["NOTION_TOKEN"]),
        _mcp("slack", "Slack", "Communication", "Read channels, search messages, and post updates to a Slack workspace.", args=["-y", "@modelcontextprotocol/server-slack"], auth_type="api_key", fields=slack, tools=["list_channels", "post_message", "search_messages", "get_thread"], docs="https://api.slack.com/", homepage="https://slack.com", featured=True, rank=6, env_keys=["SLACK_BOT_TOKEN"]),
        _rest("discord", "Discord", "Communication", "Send messages, manage channels, and read server threads.", "https://discord.com/api/v10",
              [{"name": "list_guilds", "method": "GET", "path": "/users/@me/guilds", "description": "List Discord servers"}, {"name": "send_message", "method": "POST", "path": "/channels/{channelId}/messages", "description": "Send a message"}],
              auth_type="bearer", fields=discord, docs="https://discord.com/developers/docs", featured=True, rank=7),
        _rest("telegram", "Telegram", "Communication", "Send messages and manage chats with the Telegram Bot API.", "https://api.telegram.org",
              [{"name": "send_message", "method": "POST", "path": "/bot{token}/sendMessage", "description": "Send a Telegram message"}, {"name": "get_updates", "method": "GET", "path": "/bot{token}/getUpdates", "description": "Read bot updates"}],
              auth_type="api_key", fields=telegram, docs="https://core.telegram.org/bots/api", featured=True, rank=8),
        _rest("gmail", "Gmail", "Communication", "Read, search, and send mail from a connected Gmail account.", "https://gmail.googleapis.com/gmail/v1",
              [{"name": "list_messages", "method": "GET", "path": "/users/me/messages", "description": "List Gmail messages"}, {"name": "send_message", "method": "POST", "path": "/users/me/messages/send", "description": "Send an email"}],
              auth_type="oauth2", fields=google_oauth, docs="https://developers.google.com/gmail/api", homepage="https://mail.google.com", featured=True, rank=9),
        _rest("google-drive", "Google Drive", "Productivity", "Browse, search, upload, and share files in Google Drive.", "https://www.googleapis.com/drive/v3",
              [{"name": "list_files", "method": "GET", "path": "/files", "description": "List Drive files"}, {"name": "search_files", "method": "GET", "path": "/files?q={query}", "description": "Search Drive files"}],
              auth_type="oauth2", fields=google_oauth, docs="https://developers.google.com/drive/api", homepage="https://drive.google.com", featured=True, rank=10),
        _rest("google-calendar", "Google Calendar", "Productivity", "List events, find free slots, and create calendar entries.", "https://www.googleapis.com/calendar/v3",
              [{"name": "list_events", "method": "GET", "path": "/calendars/primary/events", "description": "List calendar events"}, {"name": "create_event", "method": "POST", "path": "/calendars/primary/events", "description": "Create an event"}],
              auth_type="oauth2", fields=google_oauth, docs="https://developers.google.com/calendar/api", homepage="https://calendar.google.com", featured=True, rank=11),
        _rest("google-sheets", "Google Sheets", "Productivity", "Read and write rows in Google Sheets spreadsheets.", "https://sheets.googleapis.com/v4",
              [{"name": "get_values", "method": "GET", "path": "/spreadsheets/{spreadsheetId}/values/{range}", "description": "Read spreadsheet values"}, {"name": "append_values", "method": "POST", "path": "/spreadsheets/{spreadsheetId}/values/{range}:append", "description": "Append rows"}],
              auth_type="oauth2", fields=google_oauth, docs="https://developers.google.com/sheets/api", homepage="https://sheets.google.com", featured=True, rank=12),
        _rest("figma", "Figma", "Design", "Inspect files, nodes, components, and comments in Figma.", "https://api.figma.com/v1",
              [{"name": "get_file", "method": "GET", "path": "/files/{fileKey}", "description": "Get a Figma file"}, {"name": "list_comments", "method": "GET", "path": "/files/{fileKey}/comments", "description": "List file comments"}],
              auth_type="bearer", fields=figma, docs="https://www.figma.com/developers/api", homepage="https://figma.com", featured=True, rank=13),
        _rest("supabase", "Supabase", "Databases", "Query Supabase tables, auth users, and storage buckets.", "https://xyz.supabase.co/rest/v1",
              [{"name": "select_rows", "method": "GET", "path": "/{table}", "description": "Select rows from a table"}, {"name": "insert_row", "method": "POST", "path": "/{table}", "description": "Insert a row"}],
              auth_type="api_key", fields=supabase, docs="https://supabase.com/docs/guides/api", homepage="https://supabase.com", featured=True, rank=14),
        _mcp("postgresql", "PostgreSQL", "Databases", "Inspect schemas and run read-only SQL queries on PostgreSQL.", args=["-y", "@modelcontextprotocol/server-postgres", "{POSTGRES_URL}"], auth_type="env_vars", fields=generic_db("POSTGRES_URL", "PostgreSQL connection URL", "postgresql://user:pass@host:5432/db"), tools=["query", "list_tables", "describe_table"], docs="https://www.postgresql.org/docs/", homepage="https://postgresql.org", featured=True, rank=15, env_keys=["POSTGRES_URL"]),
        _mcp("sqlite", "SQLite", "Databases", "Inspect SQLite schemas and run local read/write SQL queries.", args=["-y", "@modelcontextprotocol/server-sqlite", "{SQLITE_DB_PATH}"], auth_type="env_vars", fields=[_field("SQLITE_DB_PATH", "SQLite database path", placeholder="./data/app.db", required=False)], tools=["read_query", "write_query", "list_tables", "describe_table"], docs="https://sqlite.org/docs.html", homepage="https://sqlite.org", featured=True, rank=16, env_keys=["SQLITE_DB_PATH"]),
        _mcp("redis", "Redis", "Databases", "Inspect keys, streams, and cache data in Redis.", args=["-y", "@modelcontextprotocol/server-redis", "{REDIS_URL}"], auth_type="env_vars", fields=generic_db("REDIS_URL", "Redis connection URL", "redis://localhost:6379/0"), tools=["get", "set", "scan_keys", "info"], docs="https://redis.io/docs/", homepage="https://redis.io", featured=True, rank=17, env_keys=["REDIS_URL"]),
        _mcp("mongodb", "MongoDB", "Databases", "Query collections and inspect schemas in MongoDB.", args=["-y", "mongodb-mcp-server"], auth_type="env_vars", fields=generic_db("MONGODB_URI", "MongoDB connection URI", "mongodb://localhost:27017/db"), tools=["find", "aggregate", "list_collections", "insert_one"], docs="https://www.mongodb.com/docs/", homepage="https://mongodb.com", featured=True, rank=18, env_keys=["MONGODB_URI"]),
        _rest("vercel", "Vercel", "Cloud & Infra", "Manage Vercel projects, deployments, domains, and logs.", "https://api.vercel.com",
              [{"name": "list_projects", "method": "GET", "path": "/v9/projects", "description": "List projects"}, {"name": "list_deployments", "method": "GET", "path": "/v6/deployments", "description": "List deployments"}],
              auth_type="bearer", fields=[_field("VERCEL_TOKEN", "Vercel access token", help_url="https://vercel.com/account/tokens")], docs="https://vercel.com/docs/rest-api", homepage="https://vercel.com", featured=True, rank=19),
        _rest("cloudflare", "Cloudflare", "Cloud & Infra", "Manage Workers, DNS records, zones, and KV namespaces.", "https://api.cloudflare.com/client/v4",
              [{"name": "list_zones", "method": "GET", "path": "/zones", "description": "List Cloudflare zones"}, {"name": "list_dns_records", "method": "GET", "path": "/zones/{zoneId}/dns_records", "description": "List DNS records"}],
              auth_type="bearer", fields=cloudflare, docs="https://developers.cloudflare.com/api/", homepage="https://cloudflare.com", featured=True, rank=20),
        _rest("aws", "AWS", "Cloud & Infra", "Inspect AWS resources across S3, EC2, Lambda, and IAM.", "https://aws.amazon.com",
              [{"name": "list_s3_buckets", "method": "GET", "path": "/s3/buckets", "description": "List S3 buckets"}, {"name": "list_functions", "method": "GET", "path": "/lambda/functions", "description": "List Lambda functions"}],
              auth_type="env_vars", fields=aws, docs="https://docs.aws.amazon.com/", homepage="https://aws.amazon.com", featured=True, rank=21),
        _mcp("docker", "Docker", "Cloud & Infra", "List containers, images, volumes, and logs on a Docker daemon.", args=["-y", "docker-mcp"], auth_type="env_vars", fields=docker, tools=["list_containers", "list_images", "container_logs", "run_container"], docs="https://docs.docker.com/", homepage="https://docker.com", featured=True, rank=22, env_keys=["DOCKER_HOST"]),
        _mcp("kubernetes", "Kubernetes", "Cloud & Infra", "Inspect pods, deployments, services, and logs in a cluster.", args=["-y", "mcp-server-kubernetes"], auth_type="env_vars", fields=kube, tools=["get_pods", "get_deployments", "get_logs", "describe_resource"], docs="https://kubernetes.io/docs/", homepage="https://kubernetes.io", featured=True, rank=23, env_keys=["KUBECONFIG"]),
        _rest("sentry", "Sentry", "Analytics", "Track errors, issues, releases, and performance traces.", "https://sentry.io/api/0",
              [{"name": "list_issues", "method": "GET", "path": "/projects/{organizationSlug}/{projectSlug}/issues/", "description": "List project issues"}, {"name": "list_releases", "method": "GET", "path": "/projects/{organizationSlug}/{projectSlug}/releases/", "description": "List releases"}],
              auth_type="bearer", fields=sentry, docs="https://docs.sentry.io/api/", homepage="https://sentry.io", featured=True, rank=24),
        _rest("datadog", "Datadog", "Analytics", "Query metrics, monitors, dashboards, and logs in Datadog.", "https://api.datadoghq.com/api/v1",
              [{"name": "query_metrics", "method": "GET", "path": "/query", "description": "Query Datadog metrics"}, {"name": "list_monitors", "method": "GET", "path": "/monitor", "description": "List monitors"}],
              auth_type="api_key", fields=datadog, docs="https://docs.datadoghq.com/api/", homepage="https://datadoghq.com", featured=True, rank=25),
        _rest("stripe", "Stripe", "CRM & Sales", "Manage customers, payments, invoices, and subscriptions with Stripe.", "https://api.stripe.com/v1",
              [{"name": "list_customers", "method": "GET", "path": "/customers", "description": "List customers"}, {"name": "list_invoices", "method": "GET", "path": "/invoices", "description": "List invoices"}],
              auth_type="bearer", fields=stripe, docs="https://docs.stripe.com/api", homepage="https://stripe.com", featured=True, rank=26),
        _rest("shopify", "Shopify", "CRM & Sales", "Read products, orders, and customers from a Shopify store.", "https://your-store.myshopify.com/admin/api/2024-10",
              [{"name": "list_products", "method": "GET", "path": "/products.json", "description": "List products"}, {"name": "list_orders", "method": "GET", "path": "/orders.json", "description": "List orders"}],
              auth_type="api_key", fields=shopify, docs="https://shopify.dev/docs/api/admin-rest", homepage="https://shopify.com", featured=True, rank=27),
        _rest("hubspot", "HubSpot", "CRM & Sales", "Manage HubSpot contacts, companies, deals, and tickets.", "https://api.hubapi.com",
              [{"name": "list_contacts", "method": "GET", "path": "/crm/v3/objects/contacts", "description": "List contacts"}, {"name": "list_deals", "method": "GET", "path": "/crm/v3/objects/deals", "description": "List deals"}],
              auth_type="bearer", fields=hubspot, docs="https://developers.hubspot.com/docs/api/overview", homepage="https://hubspot.com", featured=True, rank=28),
        _rest("salesforce", "Salesforce", "CRM & Sales", "Query and update Salesforce accounts, leads, and opportunities.", "https://your-org.my.salesforce.com/services/data/v62.0",
              [{"name": "query_records", "method": "GET", "path": "/query?q={soql}", "description": "Run a SOQL query"}, {"name": "create_account", "method": "POST", "path": "/sobjects/Account", "description": "Create an account"}],
              auth_type="bearer", fields=salesforce, docs="https://developer.salesforce.com/docs/apis", homepage="https://salesforce.com", featured=True, rank=29),
        _rest("airtable", "Airtable", "Productivity", "Read and write records in Airtable bases and tables.", "https://api.airtable.com/v0",
              [{"name": "list_records", "method": "GET", "path": "/{baseId}/{tableId}", "description": "List records"}, {"name": "create_record", "method": "POST", "path": "/{baseId}/{tableId}", "description": "Create a record"}],
              auth_type="bearer", fields=airtable, docs="https://airtable.com/developers/web/api/introduction", homepage="https://airtable.com", featured=True, rank=30),
        _rest("asana", "Asana", "Productivity", "Manage Asana projects, sections, and tasks.", "https://app.asana.com/api/1.0",
              [{"name": "list_projects", "method": "GET", "path": "/projects", "description": "List projects"}, {"name": "create_task", "method": "POST", "path": "/tasks", "description": "Create a task"}],
              auth_type="bearer", fields=asana, docs="https://developers.asana.com/docs", homepage="https://asana.com", rank=31),
        _rest("trello", "Trello", "Productivity", "Manage boards, lists, and cards in Trello.", "https://api.trello.com/1",
              [{"name": "list_boards", "method": "GET", "path": "/members/me/boards", "description": "List boards"}, {"name": "create_card", "method": "POST", "path": "/cards", "description": "Create a card"}],
              auth_type="api_key", fields=trello, docs="https://developer.atlassian.com/cloud/trello/rest/", homepage="https://trello.com", rank=32),
        _rest("clickup", "ClickUp", "Productivity", "Manage ClickUp tasks, lists, folders, and spaces.", "https://api.clickup.com/api/v2",
              [{"name": "list_tasks", "method": "GET", "path": "/list/{list_id}/task", "description": "List tasks"}, {"name": "create_task", "method": "POST", "path": "/list/{list_id}/task", "description": "Create a task"}],
              auth_type="bearer", fields=clickup, docs="https://clickup.com/api/", homepage="https://clickup.com", rank=33),
        _rest("confluence", "Confluence", "Productivity", "Search and update Confluence spaces and pages.", "https://your-domain.atlassian.net/wiki/rest/api",
              [{"name": "search_pages", "method": "GET", "path": "/content/search", "description": "Search pages"}, {"name": "create_page", "method": "POST", "path": "/content", "description": "Create a page"}],
              auth_type="api_key", fields=confluence, docs="https://developer.atlassian.com/cloud/confluence/rest/v2/", homepage="https://confluence.atlassian.com", rank=34),
        _mcp("playwright", "Playwright", "Search & Browser", "Drive a headless browser for screenshots, navigation, and UI checks.", command="npx", args=["-y", "@playwright/mcp@latest"], auth_type="none", tools=["browser_navigate", "browser_click", "browser_type", "browser_take_screenshot", "browser_snapshot"], docs="https://playwright.dev/docs/", homepage="https://playwright.dev", featured=True, rank=35),
        _mcp("puppeteer", "Puppeteer", "Search & Browser", "Automate Chrome with Puppeteer for browser tasks and scraping.", command="npx", args=["-y", "@modelcontextprotocol/server-puppeteer"], auth_type="none", tools=["puppeteer_navigate", "puppeteer_screenshot", "puppeteer_click", "puppeteer_evaluate"], docs="https://pptr.dev/", homepage="https://pptr.dev", rank=36),
        _mcp("brave-search", "Brave Search", "Search & Browser", "Search the web and find local results with the Brave Search API.", args=["-y", "@modelcontextprotocol/server-brave-search"], auth_type="api_key", fields=brave, tools=["brave_web_search", "brave_local_search"], docs="https://api.search.brave.com/app/documentation", homepage="https://brave.com/search/api/", featured=True, rank=37, env_keys=["BRAVE_API_KEY"]),
        _rest("tavily", "Tavily", "Search & Browser", "Web search, extract, and crawl endpoints optimized for LLM agents.", "https://api.tavily.com",
              [{"name": "search", "method": "POST", "path": "/search", "description": "Search the web"}, {"name": "extract", "method": "POST", "path": "/extract", "description": "Extract page content"}],
              auth_type="bearer", fields=tavily, docs="https://docs.tavily.com/", homepage="https://tavily.com", featured=True, rank=38),
        _rest("exa", "Exa", "Search & Browser", "Neural web search, research papers, and content retrieval.", "https://api.exa.ai",
              [{"name": "search", "method": "POST", "path": "/search", "description": "Neural web search"}, {"name": "get_contents", "method": "POST", "path": "/contents", "description": "Fetch page contents"}],
              auth_type="api_key", fields=exa, docs="https://docs.exa.ai/", homepage="https://exa.ai", featured=True, rank=39),
        _mcp("firecrawl", "Firecrawl", "Search & Browser", "Crawl websites and turn pages into clean markdown.", command="npx", args=["-y", "firecrawl-mcp"], auth_type="api_key", fields=firecrawl, tools=["firecrawl_scrape", "firecrawl_crawl", "firecrawl_search", "firecrawl_map"], docs="https://docs.firecrawl.dev/", homepage="https://firecrawl.dev", rank=40, env_keys=["FIRECRAWL_API_KEY"]),
        _mcp("context7", "Context7", "Dev & Git", "Fetch up-to-date, version-specific library documentation.", args=["-y", "@upstash/context7-mcp"], auth_type="api_key", fields=context7, tools=["resolve-library-id", "get-library-docs"], docs="https://github.com/upstash/context7", homepage="https://context7.com", featured=True, rank=41, env_keys=["CONTEXT7_API_KEY"]),
        _mcp("filesystem", "Filesystem", "Productivity", "Scoped file read/write access inside an explicit workspace directory.", args=["-y", "@modelcontextprotocol/server-filesystem", "."], auth_type="none", tools=["read_file", "write_file", "edit_file", "list_directory", "search_files"], docs="https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem", homepage="https://modelcontextprotocol.io", featured=True, rank=42),
        _mcp("memory", "Memory", "AI & Data", "Persistent knowledge graph memory for AI agents.", args=["-y", "@modelcontextprotocol/server-memory"], auth_type="none", tools=["create_entities", "search_nodes", "open_nodes", "create_relations"], docs="https://github.com/modelcontextprotocol/servers/tree/main/src/memory", featured=True, rank=43),
        _mcp("sequential-thinking", "Sequential Thinking", "AI & Data", "Structured step-by-step reasoning and problem solving.", args=["-y", "@modelcontextprotocol/server-sequential-thinking"], auth_type="none", tools=["sequentialthinking"], docs="https://github.com/modelcontextprotocol/servers/tree/main/src/sequentialthinking", rank=44),
        _mcp("huggingface", "Hugging Face", "AI & Data", "Search models, datasets, spaces, and papers on Hugging Face.", auth_type="bearer", fields=hf, url="https://huggingface.co/mcp", tools=["search_models", "search_datasets", "get_model_info", "list_spaces"], docs="https://huggingface.co/docs/hub/mcp", homepage="https://huggingface.co", featured=True, rank=45),
        _rest("twilio", "Twilio", "Communication", "Send SMS, WhatsApp messages, and manage calls with Twilio.", "https://api.twilio.com/2010-04-01",
              [{"name": "send_sms", "method": "POST", "path": "/Accounts/{AccountSid}/Messages.json", "description": "Send an SMS"}, {"name": "list_messages", "method": "GET", "path": "/Accounts/{AccountSid}/Messages.json", "description": "List messages"}],
              auth_type="api_key", fields=twilio, docs="https://www.twilio.com/docs/usage/api", homepage="https://twilio.com", rank=46),
        _rest("resend", "Resend", "Communication", "Send transactional email with Resend.", "https://api.resend.com",
              [{"name": "send_email", "method": "POST", "path": "/emails", "description": "Send an email"}, {"name": "list_domains", "method": "GET", "path": "/domains", "description": "List domains"}],
              auth_type="bearer", fields=resend, docs="https://resend.com/docs/api-reference", homepage="https://resend.com", featured=True, rank=47),
        _rest("sendgrid", "SendGrid", "Communication", "Send email and manage templates, contacts, and stats.", "https://api.sendgrid.com/v3",
              [{"name": "send_email", "method": "POST", "path": "/mail/send", "description": "Send an email"}, {"name": "list_templates", "method": "GET", "path": "/templates", "description": "List templates"}],
              auth_type="bearer", fields=sendgrid, docs="https://docs.sendgrid.com/api-reference", homepage="https://sendgrid.com", rank=48),
        _rest("posthog", "PostHog", "Analytics", "Query product analytics events, persons, and feature flags.", "https://us.posthog.com/api",
              [{"name": "query_events", "method": "GET", "path": "/projects/{projectId}/events", "description": "List events"}, {"name": "list_feature_flags", "method": "GET", "path": "/projects/{projectId}/feature_flags", "description": "List feature flags"}],
              auth_type="bearer", fields=posthog, docs="https://posthog.com/docs/api", homepage="https://posthog.com", rank=49),
        _rest("mixpanel", "Mixpanel", "Analytics", "Query Mixpanel events, funnels, and cohorts.", "https://mixpanel.com/api",
              [{"name": "query_events", "method": "GET", "path": "/2.0/events", "description": "Query event data"}, {"name": "list_cohorts", "method": "GET", "path": "/2.0/cohorts/list", "description": "List cohorts"}],
              auth_type="bearer", fields=mixpanel, docs="https://developer.mixpanel.com/reference/overview", homepage="https://mixpanel.com", rank=50),
        _rest("zoom", "Zoom", "Communication", "Schedule Zoom meetings and list upcoming meetings.", "https://api.zoom.us/v2",
              [{"name": "list_meetings", "method": "GET", "path": "/users/me/meetings", "description": "List meetings"}, {"name": "create_meeting", "method": "POST", "path": "/users/me/meetings", "description": "Create a meeting"}],
              auth_type="oauth2", fields=zoom, docs="https://developers.zoom.us/docs/api/", homepage="https://zoom.us", rank=51),
        _rest("calendly", "Calendly", "Productivity", "List scheduled events and invitee details from Calendly.", "https://api.calendly.com",
              [{"name": "list_events", "method": "GET", "path": "/scheduled_events", "description": "List scheduled events"}, {"name": "list_invitees", "method": "GET", "path": "/scheduled_events/{uuid}/invitees", "description": "List invitees"}],
              auth_type="bearer", fields=calendly, docs="https://developer.calendly.com/api-docs", homepage="https://calendly.com", rank=52),
        _rest("dropbox", "Dropbox", "Productivity", "List, search, upload, and share files in Dropbox.", "https://api.dropboxapi.com/2",
              [{"name": "list_folder", "method": "POST", "path": "/files/list_folder", "description": "List a folder"}, {"name": "search_files", "method": "POST", "path": "/files/search_v2", "description": "Search files"}],
              auth_type="bearer", fields=dropbox, docs="https://www.dropbox.com/developers/documentation/http/documentation", homepage="https://dropbox.com", rank=53),
        _rest("box", "Box", "Productivity", "Browse, search, and manage files and folders in Box.", "https://api.box.com/2.0",
              [{"name": "list_items", "method": "GET", "path": "/folders/{folderId}/items", "description": "List folder items"}, {"name": "search", "method": "GET", "path": "/search", "description": "Search files"}],
              auth_type="bearer", fields=box, docs="https://developer.box.com/reference/", homepage="https://box.com", rank=54),
        _rest("onedrive", "OneDrive", "Productivity", "Access Microsoft OneDrive files and folders via Graph.", "https://graph.microsoft.com/v1.0",
              [{"name": "list_files", "method": "GET", "path": "/me/drive/root/children", "description": "List files"}, {"name": "search_files", "method": "GET", "path": "/me/drive/root/search(q='{query}')", "description": "Search files"}],
              auth_type="oauth2", fields=onedrive, docs="https://learn.microsoft.com/graph/api/resources/onedrive", homepage="https://onedrive.live.com", rank=55),
    ]
    return posts


# ---------------------------------------------------------------- remote sources
def _http_json(url: str, timeout: float = 15.0) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _guess_category(text: str) -> str:
    lowered = text.lower()
    for keyword, category in (
        ("git", "Dev & Git"), ("code", "Dev & Git"), ("database", "Databases"), ("sql", "Databases"),
        ("slack", "Communication"), ("mail", "Communication"), ("chat", "Communication"), ("message", "Communication"),
        ("search", "Search & Browser"), ("browser", "Search & Browser"), ("crawl", "Search & Browser"), ("scrape", "Search & Browser"),
        ("design", "Design"), ("figma", "Design"), ("crm", "CRM & Sales"), ("sales", "CRM & Sales"),
        ("cloud", "Cloud & Infra"), ("deploy", "Cloud & Infra"), ("kubernetes", "Cloud & Infra"), ("docker", "Cloud & Infra"),
        ("analytics", "Analytics"), ("monitor", "Analytics"), ("log", "Analytics"), ("metric", "Analytics"),
        ("ai", "AI & Data"), ("llm", "AI & Data"), ("model", "AI & Data"), ("vector", "AI & Data"),
        ("calendar", "Productivity"), ("note", "Productivity"), ("task", "Productivity"), ("file", "Productivity"),
    ):
        if keyword in lowered:
            return category
    return "Productivity"


def fetch_mcp_registry(max_pages: int = 8, limit: int = 100) -> list[dict[str, Any]]:
    """Fetch paginated servers from the official MCP Registry."""
    entries: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(max_pages):
        url = f"{MCP_REGISTRY_URL}?limit={limit}" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
        try:
            payload = _http_json(url, timeout=20.0)
        except Exception:
            break
        servers = payload.get("servers") or []
        for index, row in enumerate(servers):
            server = row.get("server") if isinstance(row, dict) else None
            if not isinstance(server, dict):
                continue
            raw_name = str(server.get("name") or "")
            name = str(server.get("title") or raw_name.split("/")[-1].replace("-", " ").replace("_", " ").title())
            if not raw_name:
                continue
            description = str(server.get("description") or "")
            category = _guess_category(f"{name} {description}")
            remotes = server.get("remotes") or []
            packages = server.get("packages") or []
            transport_config: dict[str, Any] = {}
            kind = "mcp_stdio"
            for remote in remotes:
                if isinstance(remote, dict) and str(remote.get("url") or "").startswith(("http://", "https://")):
                    transport_config = {"url": str(remote["url"])}
                    kind = "mcp_http"
                    break
            if not transport_config:
                for package in packages:
                    if not isinstance(package, dict):
                        continue
                    identifier = str(package.get("identifier") or package.get("name") or "")
                    registry_type = str(package.get("registryType") or package.get("registry_type") or "npm").lower()
                    if not identifier:
                        continue
                    if registry_type in {"pypi", "python"}:
                        transport_config = {"command": "uvx", "args": [identifier]}
                    else:
                        transport_config = {"command": "npx", "args": ["-y", identifier]}
                    if package.get("transport") and isinstance(package["transport"], dict) and package["transport"].get("url"):
                        transport_config = {"url": str(package["transport"]["url"])}
                        kind = "mcp_http"
                    break
            if not transport_config:
                continue
            env_vars = []
            for package in packages:
                if isinstance(package, dict):
                    for env in package.get("environmentVariables") or []:
                        if isinstance(env, dict) and env.get("name"):
                            env_vars.append(str(env["name"]))
            fields = [
                _field(key, key.replace("_", " ").title(), required=False)
                for key in dict.fromkeys(env_vars)
            ]
            website = str(server.get("websiteUrl") or "")
            repository = server.get("repository") or {}
            homepage = website or (str(repository.get("url")) if isinstance(repository, dict) else "")
            source_slug = raw_name.split("/")[-1]
            entries.append({
                "slug": source_slug,
                "name": name,
                "description": description or f"MCP server {name}.",
                "category": category,
                "kind": kind,
                "auth_type": "api_key" if fields else "none",
                "auth_fields": fields,
                "transport_config": transport_config,
                "tools_preview": [],
                "source_tags": ["mcp-registry"],
                "logo_slug": "",
                "homepage_url": homepage,
                "docs_url": str(repository.get("url")) if isinstance(repository, dict) else website,
                "featured": False,
                "popularity_rank": 2000 + index,
                "_raw_name": raw_name,
            })
        cursor = (payload.get("metadata") or {}).get("nextCursor")
        if not cursor:
            break
    return entries


def fetch_aci_apps() -> list[dict[str, Any]]:
    """Parse ACI.dev (Apache-2.0) declarative app.json + functions.json definitions."""
    entries: list[dict[str, Any]] = []
    try:
        tree = _http_json(f"{GITHUB_API}/repos/aipotheosis-labs/aci/git/trees/main?recursive=1", timeout=25.0)
    except Exception:
        return entries
    paths = [
        item["path"] for item in (tree.get("tree") or [])
        if item.get("path", "").startswith("backend/apps/") and item["path"].endswith("/app.json")
        and "/tests/" not in item.get("path", "")
    ][:120]

    def load_one(path: str) -> dict[str, Any] | None:
        try:
            raw_url = f"https://raw.githubusercontent.com/aipotheosis-labs/aci/main/{path}"
            app = _http_json(raw_url, timeout=12.0)
            folder = path.rsplit("/", 1)[0]
            functions: list[Any] = []
            try:
                functions = _http_json(f"https://raw.githubusercontent.com/aipotheosis-labs/aci/main/{folder}/functions.json", timeout=12.0)
            except Exception:
                functions = []
            if not isinstance(app, dict):
                return None
            raw_name = str(app.get("name") or folder.rsplit("/", 1)[-1])
            display = str(app.get("display_name") or app.get("name") or raw_name.replace("_", " ").title())
            description = str(app.get("description") or f"Open-source ACI app connector for {display}.")
            auth = app.get("auth") if isinstance(app.get("auth"), dict) else {}
            auth_type_map = {"api_key": "api_key", "oauth2": "oauth2", "oauth": "oauth2", "bearer": "bearer", "none": "none", "no_auth": "none"}
            auth_type = auth_type_map.get(str(auth.get("type") or "api_key").lower(), "api_key")
            fields: list[dict[str, Any]] = []
            for item in auth.get("fields") or []:
                if isinstance(item, dict):
                    key = str(item.get("name") or item.get("key") or "").upper()
                    if key:
                        fields.append(_field(key, str(item.get("display_name") or key.replace("_", " ").title()), required=bool(item.get("required", True))))
                elif isinstance(item, str) and item.strip():
                    fields.append(_field(item.strip().upper(), item.strip().replace("_", " ").title()))
            if not fields and auth_type not in {"none", "oauth2"}:
                fields = [_field(f"{re.sub(r'[^A-Z0-9]+', '_', raw_name.upper())}_API_KEY", f"{display} API key")]
            endpoints: list[dict[str, Any]] = []
            for fn in functions if isinstance(functions, list) else []:
                if not isinstance(fn, dict) or not fn.get("name"):
                    continue
                protocol = fn.get("protocol") if isinstance(fn.get("protocol"), dict) else {}
                endpoints.append({
                    "name": str(fn["name"]),
                    "description": str(fn.get("description") or "")[:240],
                    "method": str(protocol.get("method") or "POST").upper(),
                    "path": str(protocol.get("path") or f"/{fn['name']}"),
                    "inputSchema": {"type": "object", "properties": {}},
                })
            base_url = str(app.get("base_url") or app.get("api_base_url") or app.get("homepage_url") or "https://api.example.com")
            source_slug = str(app.get("name") or folder.rsplit("/", 1)[-1]).lower().replace("_", "-")
            return {
                "slug": source_slug,
                "name": display,
                "description": description,
                "category": _guess_category(" ".join(str(item) for item in (app.get("categories") or [])) + " " + description),
                "kind": "rest_spec",
                "auth_type": auth_type,
                "auth_fields": fields,
                "transport_config": {"base_url": base_url.rstrip("/"), "endpoints": endpoints[:20]},
                "tools_preview": [
                    {"name": ep["name"], "description": ep["description"], "inputSchema": ep["inputSchema"]} for ep in endpoints[:20]
                ],
                "source_tags": ["aci-apache2"],
                "logo_slug": source_slug,
                "homepage_url": str(app.get("homepage_url") or ""),
                "docs_url": str(app.get("docs_url") or app.get("homepage_url") or ""),
                "featured": False,
                "popularity_rank": 1500,
            }
        except Exception:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(load_one, paths):
            if result:
                entries.append(result)
    return entries


def fetch_activepieces_pieces() -> list[dict[str, Any]]:
    """Fetch Activepieces (MIT) community piece names from the open-source repo."""
    entries: list[dict[str, Any]] = []
    try:
        tree = _http_json(f"{GITHUB_API}/repos/activepieces/activepieces/git/trees/main?recursive=1", timeout=30.0)
    except Exception:
        return entries
    names: set[str] = set()
    for item in tree.get("tree") or []:
        path = str(item.get("path") or "")
        match = re.match(r"^packages/pieces/community/([a-z0-9][a-z0-9-]*)/", path)
        if match:
            names.add(match.group(1))
    for index, raw_slug in enumerate(sorted(names)):
        slug = catalog.canonical_slug(raw_slug)
        display = raw_slug.replace("-", " ").replace("_", " ").title()
        field_key = re.sub(r"[^A-Z0-9]+", "_", raw_slug.upper()) + "_API_KEY"
        entries.append({
            "slug": slug,
            "name": display,
            "description": f"Open-source Activepieces piece for {display}. REST/webhook connector metadata from activepieces/activepieces (MIT).",
            "category": _guess_category(raw_slug),
            "kind": "rest_spec",
            "auth_type": "api_key",
            "auth_fields": [_field(field_key, f"{display} API key", required=False)],
            "transport_config": {"base_url": "", "endpoints": [], "source": "activepieces", "source_slug": raw_slug},
            "tools_preview": [],
            "source_tags": ["activepieces"],
            "logo_slug": raw_slug,
            "homepage_url": f"https://www.activepieces.com/pieces/{raw_slug}",
            "docs_url": f"https://github.com/activepieces/activepieces/tree/main/packages/pieces/community/{raw_slug}",
            "featured": False,
            "popularity_rank": 3000 + index,
        })
    return entries


def build_catalog(*, include_remote: bool = True, mcp_pages: int = 8) -> tuple[list[dict[str, Any]], dict[str, int]]:
    entries = curated_apps()
    stats = {"curated": len(entries)}
    if include_remote:
        for key, fn in (
            ("mcp-registry", lambda: fetch_mcp_registry(max_pages=mcp_pages)),
            ("aci-apache2", fetch_aci_apps),
            ("activepieces", fetch_activepieces_pieces),
        ):
            try:
                fresh = fn()
            except Exception:
                fresh = []
            stats[key] = len(fresh)
            entries.extend(fresh)
    merged = catalog.merge_entries(entries)
    stats["merged"] = len(merged)
    stats["raw"] = len(entries)
    return merged, stats


def write_seed(path: Path | None = None, *, include_remote: bool = True, mcp_pages: int = 8) -> dict[str, int]:
    merged, stats = build_catalog(include_remote=include_remote, mcp_pages=mcp_pages)
    target = path or SEED_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"version": 1, "generated_by": "orx catalog sync", "apps": merged}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return stats


def sync_catalog(db: Any) -> dict[str, Any]:
    """Refresh the live catalog from open-source registries with offline fallback."""
    mode = "live"
    try:
        merged, stats = build_catalog(include_remote=True, mcp_pages=6)
        if len(merged) <= len(curated_apps()):
            raise RuntimeError("remote sources unavailable")
    except Exception as exc:  # noqa: BLE001 - offline fallback keeps ORX usable
        mode = "offline-seed"
        merged = catalog.load_seed()
        if not merged:
            merged, stats = build_catalog(include_remote=False)
        else:
            stats = {"offline_seed": len(merged)}
        stats["fallback_reason"] = str(exc)[:160]
    saved = db.upsert_catalog_items(merged)
    return {
        "ok": True,
        "mode": mode,
        "synced": saved,
        "total": db.count_catalog(),
        "source_stats": stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forgecorp-catalog-sync", description="Build the bundled ORX app/MCP catalog seed.")
    parser.add_argument("--output", default=str(SEED_PATH))
    parser.add_argument("--offline", action="store_true", help="Build curated-only seed without network")
    parser.add_argument("--pages", type=int, default=10, help="MCP Registry pages (100 servers each)")
    args = parser.parse_args(argv)
    stats = write_seed(Path(args.output), include_remote=not args.offline, mcp_pages=args.pages)
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
