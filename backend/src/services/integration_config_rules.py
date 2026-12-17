
from __future__ import annotations

from dataclasses import dataclass, field

TENANT_OWNED = "tenant_owned"
PLATFORM_OWNED = "platform_owned"


@dataclass(frozen=True)
class ConnectorField:
    name: str
    label: str
    is_secret: bool = False
    is_url: bool = False
    required: bool = True


@dataclass(frozen=True)
class ConnectorSpec:
    key: str
    display_name: str
    ownership: str
    capabilities_gated: str
    fields: tuple[ConnectorField, ...] = ()
    content_policy: str = ""
    fallback_allowed: bool = True
    fallback_allowed_in_production: bool = True
    egress_allowlist: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_tenant_owned(self) -> bool:
        return self.ownership == TENANT_OWNED

    def secret_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.is_secret)

    def url_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.is_url)

    def missing(self, config: dict, secrets: dict) -> tuple[str, ...]:
        out: list[str] = []
        for f in self.fields:
            if not f.required:
                continue
            present = (secrets.get(f.name) if f.is_secret else config.get(f.name))
            if not present:
                out.append(f.name)
        return tuple(out)


_SPECS: tuple[ConnectorSpec, ...] = (
    ConnectorSpec(
        key="email",
        display_name="Outbound email",
        ownership=TENANT_OWNED,
        capabilities_gated=(
            "Sending proposals, approval notifications and password resets."
        ),
        content_policy=(
            "Message bodies you compose, recipient addresses, and the deal or "
            "account names referenced in them."
        ),
        fields=(
            ConnectorField("from_address", "From address"),
            ConnectorField("provider", "Provider (smtp / graph)"),
            ConnectorField("host", "SMTP host", required=False),
            ConnectorField("username", "SMTP username", required=False),
            ConnectorField("password", "SMTP password", is_secret=True, required=False),
        ),
        fallback_allowed_in_production=False,
    ),
    ConnectorSpec(
        key="teams",
        display_name="Microsoft Teams notifications",
        ownership=TENANT_OWNED,
        capabilities_gated=(
            "Deal-stalled broadcasts and per-opportunity channels."
        ),
        content_policy=(
            "Opportunity names, amounts and stage, posted into the channel you "
            "nominate."
        ),
        fields=(
            ConnectorField("default_team_id", "Default Team id"),
            ConnectorField("channels_by_region", "Region → channel map", required=False),
        ),
        fallback_allowed_in_production=False,
        depends_on=("microsoft_graph",),
    ),
    ConnectorSpec(
        key="microsoft_graph",
        display_name="Microsoft Graph",
        ownership=TENANT_OWNED,
        capabilities_gated="Teams posting, calendar and mailbox access.",
        content_policy="Whatever the dependent feature sends; see those entries.",
        fields=(
            ConnectorField("tenant_id", "Directory (tenant) id"),
            ConnectorField("client_id", "Application (client) id"),
            ConnectorField("client_secret", "Client secret", is_secret=True),
        ),
        egress_allowlist=("graph.microsoft.com", "login.microsoftonline.com"),
    ),
    ConnectorSpec(
        key="entra_sso",
        display_name="Entra ID single sign-on",
        ownership=TENANT_OWNED,
        capabilities_gated=(
            "Single sign-on. Members of this organization cannot sign in with "
            "their Microsoft account until it is configured."
        ),
        content_policy=(
            "Nothing is sent. Microsoft returns the signing-in person's name, "
            "email and directory id to us."
        ),
        fields=(
            ConnectorField("tenant_id", "Directory (tenant) id"),
            ConnectorField("client_id", "Application (client) id"),
            ConnectorField("client_secret", "Client secret", is_secret=True),
        ),
        egress_allowlist=("login.microsoftonline.com", "graph.microsoft.com"),
        fallback_allowed=True,
        fallback_allowed_in_production=True,
    ),
    ConnectorSpec(
        key="llm",
        display_name="AI model provider",
        ownership=TENANT_OWNED,
        capabilities_gated="Every AI agent — StaffMind, Deal Coach, the Scribe.",
        content_policy=(
            "Meeting transcripts, customer emails and deal commercials are sent "
            "to the model provider as prompt content."
        ),
        fields=(
            ConnectorField("provider_kind", "Provider (claude / openai_compat)"),
            ConnectorField("api_key", "API key", is_secret=True),
            ConnectorField("base_url", "Base URL", is_url=True, required=False),
            ConnectorField("default_model", "Default model", required=False),
        ),
    ),
    ConnectorSpec(
        key="clm",
        display_name="Contract lifecycle (CLM)",
        ownership=TENANT_OWNED,
        capabilities_gated="Contract requests and executed-contract sync.",
        content_policy="Opportunity, account and contract-value details.",
        fields=(
            ConnectorField("base_url", "CLM base URL", is_url=True),
            ConnectorField("api_token", "API token", is_secret=True),
        ),
    ),
    ConnectorSpec(
        key="delivery_pmo",
        display_name="Delivery PMO",
        ownership=TENANT_OWNED,
        capabilities_gated="Book-of-Business snapshots and the delivery hand-off.",
        content_policy="Won opportunities and their delivery metadata.",
        fields=(
            ConnectorField("base_url", "PMO base URL", is_url=True),
            ConnectorField("api_token", "API token", is_secret=True),
        ),
    ),
    ConnectorSpec(
        key="dynamics",
        display_name="Dynamics 365 migration",
        ownership=TENANT_OWNED,
        capabilities_gated="One-time import of accounts, contacts, leads and deals.",
        content_policy="Reads only; nothing is sent.",
        fields=(
            ConnectorField("base_url", "Dynamics base URL", is_url=True),
            ConnectorField("client_id", "Client id"),
            ConnectorField("client_secret", "Client secret", is_secret=True),
        ),
        egress_allowlist=("dynamics.com", "login.microsoftonline.com"),
    ),
    ConnectorSpec(
        key="fireflies",
        display_name="Fireflies",
        ownership=TENANT_OWNED,
        capabilities_gated="Meeting transcript ingestion.",
        content_policy="Reads transcripts; nothing is sent.",
        fields=(ConnectorField("api_key", "API key", is_secret=True),),
        egress_allowlist=("fireflies.ai",),
    ),
    ConnectorSpec(
        key="notion",
        display_name="Notion",
        ownership=TENANT_OWNED,
        capabilities_gated="Knowledge-base sync.",
        content_policy="Reads pages; nothing is sent.",
        fields=(ConnectorField("api_key", "API key", is_secret=True),),
        egress_allowlist=("notion.com", "notion.so"),
    ),
    ConnectorSpec(
        key="exa",
        display_name="Exa web search",
        ownership=PLATFORM_OWNED,
        capabilities_gated="Company research from the open web.",
        content_policy=(
            "Sends company and person names as search queries; nothing else leaves."
        ),
        fields=(ConnectorField("api_key", "API key", is_secret=True),),
        egress_allowlist=("api.exa.ai",),
    ),
    ConnectorSpec(
        key="sec_edgar",
        display_name="SEC EDGAR",
        ownership=TENANT_OWNED,
        capabilities_gated="US company filings in company research.",
        content_policy="Sends company names as search queries; nothing else leaves.",
        egress_allowlist=("data.sec.gov", "www.sec.gov"),
    ),
)

SPECS: dict[str, ConnectorSpec] = {s.key: s for s in _SPECS}
CONNECTOR_KEYS: tuple[str, ...] = tuple(SPECS)

TENANT_CONFIGURABLE: tuple[str, ...] = tuple(
    k for k, s in SPECS.items() if s.is_tenant_owned
)


def spec(connector: str) -> ConnectorSpec:
    try:
        return SPECS[connector]
    except KeyError:
        raise ValueError(
            f"Unknown connector {connector!r}. Known: {', '.join(sorted(SPECS))}"
        ) from None


def fallback_permitted(connector: str, *, is_production: bool) -> bool:
    s = spec(connector)
    if not s.fallback_allowed:
        return False
    if is_production and not s.fallback_allowed_in_production:
        return False
    return True


def describe() -> list[dict]:
    return [
        {
            "key": s.key,
            "display_name": s.display_name,
            "ownership": s.ownership,
            "capabilities_gated": s.capabilities_gated,
            "content_policy": s.content_policy,
            "depends_on": list(s.depends_on),
            "fields": [
                {
                    "name": f.name, "label": f.label,
                    "is_secret": f.is_secret, "is_url": f.is_url,
                    "required": f.required,
                }
                for f in s.fields
            ],
        }
        for s in _SPECS
    ]
