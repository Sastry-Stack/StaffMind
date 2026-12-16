"""Which email domains belong to which organization.

This table replaces a module-level constant:

    _ALLOWED_EMAIL_DOMAINS = {"pinacca.com"}

That constant lived in a pydantic field validator, which is why it had to be a
constant — a validator runs before anything knows which organization a request
concerns, so it could never have asked. The consequence was that registration
and local login were hard-wired to one company's email domain, and a second
tenant's staff could not sign in at all.

WHY THE DOMAIN IS GLOBALLY UNIQUE
---------------------------------
A domain maps to at most ONE organization, enforced by the store rather than by
application code. If two orgs could both claim `appstekcorp.com`, then
"which tenant does this person belong to?" would have two answers and the login
path would have to pick one — which is exactly the arbitrary-tenant bug this
work exists to remove (finding C-2).

WHAT A DOMAIN IS AND IS NOT GOOD FOR
------------------------------------
It resolves a LOCAL login — email and password, where the address is the only
signal available. It does NOT resolve a federated login: there the tenant comes
from the identity provider's verified directory id, because an email domain is
an attribute a directory asserts about itself and can be an unverified vanity
domain, while a guest's address is the mangled `user_contoso.com#EXT#@…` form
(Phase 8, RES-01).

`is_verified` exists so that distinction can be enforced later without a
migration: an unverified domain is a routing hint, a verified one is a claim.
Nothing reads it yet, and nothing should pretend it does.
"""

from __future__ import annotations

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class OrgEmailDomain(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "org_email_domains"

    #: Lowercased, no leading '@'. Globally unique — see the module docstring.
    domain: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)

    #: Reserved for Phase 8's federation work. A domain claimed but not proven
    #: is a hint; a verified one is a claim. Defaults false so nothing is
    #: silently treated as proven.
    is_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    #: The domain shown to a user as "your organization's" address.
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )

    __table_args__ = (
        # Belt and braces alongside the column-level unique: this one names the
        # tenant explicitly, so a reader of the schema sees that a domain
        # belongs to exactly one org rather than inferring it.
        UniqueConstraint("domain", name="uq_org_email_domains_domain"),
    )

    def __repr__(self) -> str:
        return f"<OrgEmailDomain {self.domain} org={self.org_id}>"
