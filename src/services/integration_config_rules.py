"""What every integration needs, declared once. Pure — no DB, no I/O.

Follows the house convention for rules modules (`coach_rules`, `email_rules`,
`export_rules`, `contact_relationship_rules`): the decisions live somewhere a
reviewer can read top to bottom without a database.

THREE DECLARATIONS THAT MATTER MORE THAN THE FIELD LISTS
--------------------------------------------------------
**`ownership`** separates DAT-07 from everything else. A tenant-owned connector
holds that customer's credentials and that customer configures it. A
platform-owned one holds no tenant data and only a platform role may touch it.
Getting this wrong in either direction is a real fault: a tenant editing
platform configuration, or a customer unable to supply their own credentials.

**`fallback_allowed_in_production`** is the leak prevention. Email and Teams are
`False`, and that is the single most important line in this file. A silent
fallback to the deployment default is not "degraded" for those two — it means a
customer's proposal leaves from the vendor's mailbox, and a customer's deal
names appear in the vendor's Teams. The failure mode is not "no mail"; it is
"mail from the wrong company".

**`content_policy`** says what each connector forwards to a third party. It is
rendered on the tenant's OWN settings screen, so forwarding is disclosed rather
than discovered (EVT-11). A customer should not learn from an incident that
their meeting transcripts were leaving the building.
"""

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
    #: What stops working when this is unconfigured. Rendered verbatim as the
    #: honest-absence message, so the refusal says what the tenant has lost
    #: rather than naming a connector they may not recognise.
    capabilities_gated: str
    fields: tuple[ConnectorField, ...] = ()
    #: What leaves the building. Disclosed on the tenant's settings screen.
    content_policy: str = ""
    #: May this connector fall back to the deployment's env vars at all?
    fallback_allowed: bool = True
    #: ...and may it do so in PRODUCTION? False for anything whose fallback
    #: would act as the wrong company.
    fallback_allowed_in_production: bool = True
    #: Host suffixes an outbound URL may point at (ISO-11). Empty means the
    #: tenant may choose — true for their own CLM, false for Microsoft Graph.
    egress_allowlist: tuple[str, ...] = ()
    #: Connectors whose credentials this one borrows.
    depends_on: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_tenant_owned(self) -> bool:
        return self.ownership == TENANT_OWNED

    def secret_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.is_secret)

    def url_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields if f.is_url)

    def missing(self, config: dict, secrets: dict) -> tuple[str, ...]:
        """Required fields this configuration does not supply."""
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
        # THE line. A tenant with no email configuration must be refused, never
        # fall through to the deployment mailbox — otherwise their customer
        # receives a proposal from a company they have never heard of.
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
        # Same reasoning as email, and this one is finding C-5: the global
        # fallback would post a customer's stalled deals into the vendor's own
        # Teams team.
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
            # Deliberately the same three names as `microsoft_graph` above:
            # an org that registered ONE application for both can be read by
            # eye across the two rows, and a reviewer comparing them does not
            # have to translate vocabulary to spot a mismatch.
            ConnectorField("tenant_id", "Directory (tenant) id"),
            ConnectorField("client_id", "Application (client) id"),
            ConnectorField("client_secret", "Client secret", is_secret=True),
        ),
        # The tenant does NOT supply a redirect URI. It is this deployment's
        # own callback, identical for every org, and letting a tenant type it
        # would be an open redirect in the middle of an auth flow.
        egress_allowlist=("login.microsoftonline.com", "graph.microsoft.com"),
        # TRUE ONLY FOR THE INCUMBENT, AND ONLY FOR NOW.
        #
        # Email and Teams are False because a silent fallback sends mail from
        # the wrong company. The equivalent here is worse — it would send a
        # tenant's users to ANOTHER tenant's directory to authenticate — so
        # this flag is not a judgement that SSO is less sensitive than email.
        #
        # It is True because Pinacca's credentials live in `ENTRA_*` env vars
        # today, and the migration strategy is that the incumbent notices
        # nothing: its row is `fallback_mode=platform` and keeps using them.
        # Every other org is `fail_closed` by default and must never reach
        # this path. Setting `platform` is already platform-role-only.
        #
        # Flip this to False once Pinacca holds its own row — at which point
        # no org has any business borrowing the deployment's identity.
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
        # PLATFORM_OWNED (2026-12-04, at the org's request): Exa is OUR search
        # supplier, not an account a customer brings. Every organisation whose
        # StaffMind has research switched on searches through the install's own key
        # (`EXA_API_KEY`), so turning research on is the only decision anyone
        # makes — there is no second, invisible step naming each org.
        #
        # Safe to share in a way the tenant-owned connectors are not: this one
        # never acts AS the tenant. It sends a company or person NAME to a
        # search engine and reads public pages back; nothing is sent on their
        # behalf and nothing identifies them to Exa (see content_policy).
        #
        # The cost moves to the install, which is the real consequence — and
        # it is already metered per org: RESEARCH_BUDGET_CEILING_USD, the
        # per-org monthly budget and the per-subject cap all predate this and
        # all keep working, because the ledger bills the ORG for the run
        # whoever's key paid the vendor.
        #
        # An org that genuinely has its own Exa account still overrides, via
        # ORGCFG__<SLUG>__EXA__API_KEY, which outranks the platform key.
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

#: Connectors a TENANT administrator may configure. The rest are platform-only
#: (DAT-07, ADM-05).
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
    """May this connector fall back to the deployment's env vars right now?

    The production distinction is the point. A fallback is a reasonable
    convenience on a developer's laptop, where the "wrong company" it would act
    as is nobody. In production it is a customer receiving mail from a vendor
    they did not hire.
    """
    s = spec(connector)
    if not s.fallback_allowed:
        return False
    if is_production and not s.fallback_allowed_in_production:
        return False
    return True


def describe() -> list[dict]:
    """The catalogue, for the settings screen. Secrets are never included —
    only their names, so the UI knows which inputs are write-only."""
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
