#!/usr/bin/env python3
# OPERATOR-ONLY: cross-tenant repair script. Run by ops on the host against a
# single org. Never wire this into an HTTP route.
"""Repair account mappings left wrong or missing by the D365 load.

WHY THIS EXISTS
---------------
The Dynamics import is faithful to its source: it links a contact/lead to an
account only when the source names a company that matches an account by
normalized name, and it records an honest miss otherwise. That is the right
law. But it means two defects in the SOURCE arrive intact in the StaffMind:

  R1  A contact filed under the WRONG company. One export batch
      (createdon 2026-05-27T15:3x, 141 rows) has the `account` column
      alphabetically zipped onto unrelated people -- a @usbank.com director
      filed under "Accenture". The SAME people appear in the leads export with
      their real employer, so the leads file is the corrective source.

  R2  A lead whose company is real but was never an account in D365, so the
      importer correctly made it a net-new-company lead. Once the org decides
      those companies ARE accounts, the accounts have to exist and the leads
      have to move onto them (rule 14: existing-account OR net-new, never both).

Both repairs go through the governed services (audit row per change, Iron
Rule 4 on every FK) -- never raw UPDATEs.

DEFAULT IS DRY RUN. It prints the plan and writes it to
evidence/d365-repair/<isodate>-plan.csv for review. Nothing is written to the
database without --apply.

  python scripts/repair_d365_mappings.py --csv-dir ~/Downloads --org-slug pinacca
  python scripts/repair_d365_mappings.py --csv-dir ~/Downloads --org-slug pinacca --apply
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import difflib
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select, text  # noqa: E402

from src.db.session import get_session_factory  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.models.contact import Contact  # noqa: E402
from src.models.lead import Lead  # noqa: E402
from src.models.organization import Organization  # noqa: E402
from src.models.user import User, UserRole  # noqa: E402
from src.schemas.account import AccountCreate  # noqa: E402
from src.services.account_service import AccountService, normalize_name  # noqa: E402
from src.services.base import ActorContext  # noqa: E402
from src.services.contact_service import ContactService  # noqa: E402
from src.services.lead_service import LeadService  # noqa: E402

#: Two account names this similar are the SAME company recorded twice
#: ("Capital One" / "Capital One Financial"), not a mis-file. Re-pointing
#: between them would churn rows and hide the real defect, which is a
#: duplicate account. Reported separately instead.
DUPLICATE_NAME_RATIO = 0.75

#: A proposed new account this similar to one that already exists is almost
#: always the SAME company spelled differently ("Cancer Council NSW" vs "NSW
#: Cancer Council", "American Bureau of shipping" vs "American Bureau of
#: Shipping (ABS)"). Creating it would split one company's book of business
#: across two records -- a worse defect than the unlinked lead we set out to
#: fix. Held for a human instead. Same trigram measure the dedup surface uses.
SUGGEST_SIMILARITY = 0.62

#: The 12 lead companies that closely matched an account already in the StaffMind.
#: Reviewed by the org 2026-08-31: eleven are the SAME company spelled
#: differently (or a typo on one side), so the lead links to the account that
#: exists; "Schneider Downs" is an accounting firm and "Schneider" is a
#: trucking company, so that one is genuinely new. Recorded here rather than
#: solved by lowering the similarity threshold, because these are judgements a
#: person made -- the next import should ask again, not inherit a guess.
REVIEWED_MATCHES: dict[str, str | None] = {
    "cancer council nsw": "NSW Cancer Council",
    "university of technology sydney": "UTS University of Technology Sydney",
    "international justice mission (ijm)": "International Justice Mission",
    "american bureau of shipping": "American Bureau of Shipping (ABS)",
    "fairfax nonatal associates": "Fairfax Neonatal Associates",
    "wellington management": "Wellington Mangement",
    "university of minnasota": "University of Minnesota",
    "pnc financial services": "Pnc Financial Services Group, Inc.",
    "pnc financial group": "Pnc Financial Services Group, Inc.",
    "gii apparrel": "GIII Apparrel Group",
    "tamko building products": "TAMKO Building",
    #: None = confirmed DIFFERENT company; create it.
    "schneider downs": None,
}

CONTACTS_CSV = "d365-contacts (2).csv"
LEADS_CSV = "d365-leads (2).csv"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", errors="replace") as fh:
        return list(csv.DictReader(fh))


def first_email(raw: str | None) -> str:
    """D365 stores multi-address strings in emailaddress1; the first wins.

    Mirrors `dynamics_migration.clean_email` -- kept in step deliberately, so
    a contact matched here is the contact the importer created."""
    return (raw or "").strip().lower().split(",")[0].strip()


def near_duplicate(a: str, b: str) -> bool:
    ratio = difflib.SequenceMatcher(None, normalize_name(a), normalize_name(b)).ratio()
    return ratio >= DUPLICATE_NAME_RATIO


class Plan:
    """Every row the run would change, and every row it deliberately would not."""

    def __init__(self) -> None:
        self.repoint: list[dict] = []          # R1 contact -> correct account
        self.create_accounts: list[str] = []   # R2 account names to create
        self.link_leads: list[dict] = []       # R2 lead -> account
        self.needs_review: list[dict] = []     # R2 name close to an existing account
        self.rename_leads: list[dict] = []     # R3 lead -> source subject
        self.skipped: list[dict] = []          # with a reason, always reported


async def build_plan(session, org_id: uuid.UUID, csv_dir: Path) -> Plan:
    leads_csv = read_csv(csv_dir / LEADS_CSV)

    # email -> company, from the LEADS export. This is the corrective source
    # for R1: the same person, exported from a table the corrupt batch did not
    # touch.
    lead_company: dict[str, str] = {}
    for row in leads_csv:
        email = first_email(row.get("email"))
        company = (row.get("company") or "").strip()
        if email and company:
            lead_company[email] = company

    accounts = (
        await session.execute(
            select(Account).where(
                Account.org_id == org_id, Account.is_deleted.is_(False)
            )
        )
    ).scalars().all()
    by_norm = {a.normalized_name: a for a in accounts}
    by_name = {a.name: a for a in accounts}
    acct_by_id = {a.id: a for a in accounts}

    plan = Plan()

    # ------------------------------------------------------------------ R1
    staffmind_contacts = (
        await session.execute(
            select(Contact).where(
                Contact.org_id == org_id, Contact.is_deleted.is_(False)
            )
        )
    ).scalars().all()
    by_email = {
        (c.email or "").strip().lower(): c for c in staffmind_contacts if c.email
    }

    for email, company in lead_company.items():
        contact = by_email.get(email)
        if contact is None or contact.account_id is None:
            # Not in the StaffMind, or has no account at all. A blank account is a
            # source gap, not a mis-file -- out of scope for this repair.
            continue
        target = by_norm.get(normalize_name(company))
        if target is None or target.id == contact.account_id:
            continue
        current = acct_by_id.get(contact.account_id)
        current_name = current.name if current else "?"
        if near_duplicate(current_name, company):
            plan.skipped.append({
                "kind": "duplicate_account",
                "who": f"{contact.first_name} {contact.last_name}",
                "email": email,
                "detail": (
                    f"{current_name!r} vs {company!r} -- same company recorded "
                    "twice; merge the accounts, do not move the contact"
                ),
            })
            continue
        plan.repoint.append({
            "contact_id": contact.id,
            "who": f"{contact.first_name} {contact.last_name}",
            "email": email,
            "from": current_name,
            "to": target.name,
            "to_id": target.id,
        })

    # ------------------------------------------------------------------ R2
    staffmind_leads = (
        await session.execute(
            select(Lead).where(
                Lead.org_id == org_id,
                Lead.is_deleted.is_(False),
                Lead.account_id.is_(None),
            )
        )
    ).scalars().all()

    async def closest_existing(name: str) -> tuple[str, float] | None:
        """Nearest existing account by trigram similarity, or None."""
        row = (
            await session.execute(
                text(
                    "SELECT name, similarity(normalized_name, :n) AS sim "
                    "FROM accounts WHERE org_id = :o AND is_deleted = false "
                    "AND similarity(normalized_name, :n) >= :t "
                    "ORDER BY sim DESC LIMIT 1"
                ),
                {"n": normalize_name(name), "o": str(org_id), "t": SUGGEST_SIMILARITY},
            )
        ).first()
        return (row[0], float(row[1])) if row else None

    wanted: dict[str, str] = {}   # normalized -> display name to create
    held: set[str] = set()        # normalized names held for review
    for lead in staffmind_leads:
        company = (lead.company_name or "").strip()
        if not company:
            plan.skipped.append({
                "kind": "lead_no_company",
                "who": lead.subject,
                "email": lead.contact_email or "",
                "detail": "D365 gives this lead no company at all -- nothing to map to",
            })
            continue
        norm = normalize_name(company)
        if norm in by_norm:
            plan.link_leads.append({
                "lead_id": lead.id, "subject": lead.subject,
                "company": company, "to": by_norm[norm].name,
                "to_id": by_norm[norm].id,
            })
        elif norm in held:
            continue
        else:
            decided = REVIEWED_MATCHES.get(norm, "__unreviewed__")
            if decided is not None and decided != "__unreviewed__":
                match = by_name.get(decided)
                if match is None:
                    plan.skipped.append({
                        "kind": "reviewed_match_missing",
                        "who": lead.subject, "email": "",
                        "detail": f"reviewed match {decided!r} is not an account here",
                    })
                    continue
                plan.link_leads.append({
                    "lead_id": lead.id, "subject": lead.subject,
                    "company": company, "to": match.name, "to_id": match.id,
                })
                continue
            if decided is None:
                wanted.setdefault(norm, company)
                plan.link_leads.append({
                    "lead_id": lead.id, "subject": lead.subject,
                    "company": company, "to": company, "to_id": None,
                })
                continue
            near = await closest_existing(company)
            if near is not None:
                held.add(norm)
                plan.needs_review.append({
                    "company": company,
                    "closest": near[0],
                    "similarity": round(near[1], 2),
                })
                continue
            wanted.setdefault(norm, company)
            plan.link_leads.append({
                "lead_id": lead.id, "subject": lead.subject,
                "company": company, "to": company, "to_id": None,
            })
    plan.create_accounts = sorted(wanted.values(), key=str.lower)

    # ------------------------------------------------------------------ R3
    # Naming (org, 2026-08-31): a migrated lead is named for what the SOURCE
    # calls it; the person is appended only where that exact name is taken.
    # The earlier always-compose rule left "AI4 Lead Tammy Fluegge" on rows
    # that never needed disambiguating, so give the source name back wherever
    # it is free. Deterministic order (source id) so the same row wins the bare
    # name on every run.
    source_subject = {
        (r.get("source_record_id") or "").strip(): (r.get("subject") or "").strip()
        for r in leads_csv
        if (r.get("source_record_id") or "").strip()
    }
    migrated = (
        await session.execute(
            select(Lead)
            .where(Lead.org_id == org_id, Lead.source_system == "dynamics")
            .order_by(Lead.source_record_id)
        )
    ).scalars().all()
    #: Names currently in use, case-folded. Updated as the plan is built so two
    #: leads are never planned onto one name.
    taken = {
        (row[0] or "").strip().casefold()
        for row in (
            await session.execute(select(Lead.subject).where(Lead.org_id == org_id))
        ).all()
    }
    for lead in migrated:
        want = source_subject.get((lead.source_record_id or "").strip(), "")
        current = (lead.subject or "").strip()
        if not want or want == current:
            continue
        if want.casefold() in taken:
            # Someone else legitimately holds the source name -- this row is
            # one of the collisions the person suffix exists for. Leave it.
            continue
        taken.discard(current.casefold())
        taken.add(want.casefold())
        plan.rename_leads.append({
            "lead_id": lead.id, "from": current, "to": want,
        })

    return plan


def write_plan(plan: Plan, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"{stamp}-plan.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(
            ["repair", "record", "who_or_subject", "email", "from", "to", "note"]
        )
        for r in plan.repoint:
            w.writerow([
                "R1-repoint-contact", r["contact_id"], r["who"], r["email"],
                r["from"], r["to"], "",
            ])
        for name in plan.create_accounts:
            w.writerow([
                "R2-create-account", "", name, "", "", name,
                "company named by a lead, absent from accounts",
            ])
        for r in plan.link_leads:
            w.writerow([
                "R2-link-lead", r["lead_id"], r["subject"], "", r["company"],
                r["to"], "" if r["to_id"] else "account created by this run",
            ])
        for r in plan.rename_leads:
            w.writerow([
                "R3-rename-lead", r["lead_id"], r["to"], "", r["from"], r["to"],
                "source subject was free; person suffix no longer needed",
            ])
        for r in plan.needs_review:
            w.writerow([
                "REVIEW-possible-duplicate", "", r["company"], "", r["company"],
                r["closest"],
                f"similarity {r['similarity']} to an existing account -- "
                "confirm same company (link) or different (create)",
            ])
        for s in plan.skipped:
            w.writerow([
                f"SKIPPED-{s['kind']}", "", s["who"], s["email"], "", "",
                s["detail"],
            ])
    return path


async def apply_plan(
    session, actor: ActorContext, plan: Plan, region_id: uuid.UUID
) -> dict[str, int]:
    counts = {
        "contacts_repointed": 0, "accounts_created": 0,
        "leads_linked": 0, "leads_renamed": 0, "errors": 0,
    }
    errors: list[str] = []

    contacts = ContactService(session, actor)
    for r in plan.repoint:
        try:
            await contacts.update(r["contact_id"], account_id=r["to_id"])
            counts["contacts_repointed"] += 1
        except Exception as exc:  # noqa: BLE001 - report, never abort the batch
            counts["errors"] += 1
            errors.append(f"contact {r['who']}: {exc}")

    account_svc = AccountService(session, actor)
    created: dict[str, uuid.UUID] = {}
    for name in plan.create_accounts:
        try:
            acct = await account_svc.create(
                AccountCreate(name=name, region_id=region_id)
            )
            created[normalize_name(name)] = acct.id
            counts["accounts_created"] += 1
        except Exception as exc:  # noqa: BLE001
            counts["errors"] += 1
            errors.append(f"account {name!r}: {exc}")

    leads = LeadService(session, actor)
    for r in plan.link_leads:
        target = r["to_id"] or created.get(normalize_name(r["company"]))
        if target is None:
            counts["errors"] += 1
            errors.append(
                f"lead {r['subject']!r}: account {r['company']!r} was not created"
            )
            continue
        try:
            # account_id set + company_name cleared in one governed call --
            # rule 14's exclusive branch, enforced by LeadService.update.
            await leads.update(r["lead_id"], account_id=target)
            counts["leads_linked"] += 1
        except Exception as exc:  # noqa: BLE001
            counts["errors"] += 1
            errors.append(f"lead {r['subject']!r}: {exc}")

    for r in plan.rename_leads:
        try:
            await leads.update(r["lead_id"], subject=r["to"])
            counts["leads_renamed"] += 1
        except Exception as exc:  # noqa: BLE001
            counts["errors"] += 1
            errors.append(f"rename {r['from']!r} -> {r['to']!r}: {exc}")

    for line in errors[:40]:
        print(f"  ERROR {line}")
    if len(errors) > 40:
        print(f"  ... and {len(errors) - 40} more errors")
    return counts


async def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--csv-dir", required=True, type=Path,
        help="directory holding the d365-*.csv exports",
    )
    ap.add_argument(
        "--org-slug", default=None,
        help="organization slug (default: the only org)",
    )
    ap.add_argument(
        "--apply", action="store_true",
        help="write the changes (default: dry run)",
    )
    ap.add_argument(
        "--out-dir", type=Path, default=REPO_ROOT / "evidence" / "d365-repair",
    )
    args = ap.parse_args()

    factory = get_session_factory()
    async with factory() as session:
        stmt = select(Organization)
        if args.org_slug:
            stmt = stmt.where(Organization.slug == args.org_slug)
        orgs = (await session.execute(stmt)).scalars().all()
        if len(orgs) != 1:
            print(
                f"Need exactly one org; matched {len(orgs)}. Pass --org-slug.",
                file=sys.stderr,
            )
            return 1
        org = orgs[0]

        admin = (
            await session.execute(
                select(User)
                .where(User.org_id == org.id)
                .where(User.role.in_([UserRole.ORG_ADMIN, UserRole.SUPER_ADMIN]))
                .limit(1)
            )
        ).scalars().first()
        if admin is None:
            print("No org_admin/super_admin to act as.", file=sys.stderr)
            return 1
        actor = ActorContext(
            org_id=org.id, user_id=admin.id, role=admin.role.value,
            region_id=admin.region_id, is_restricted_partner=False,
        )

        plan = await build_plan(session, org.id, args.csv_dir)
        path = write_plan(plan, args.out_dir)

        print(f"\nOrg: {org.name}   acting as: {admin.email} ({admin.role.value})")
        print(f"\n  R1  contacts filed under the wrong company : {len(plan.repoint):>5}")
        print(f"  R2  accounts to create                     : {len(plan.create_accounts):>5}")
        print(f"  R2  leads to link to an account            : {len(plan.link_leads):>5}")
        print(f"  R3  leads renamed to their source subject   : {len(plan.rename_leads):>5}")
        print(f"      HELD for review (looks like an existing acct): {len(plan.needs_review):>3}")
        print(f"      deliberately skipped (reasons in file) : {len(plan.skipped):>5}")
        print(f"\n  plan written to {path}")

        if not args.apply:
            print("\nDRY RUN -- nothing written. Re-run with --apply to execute.")
            return 0

        print("\nApplying...")
        counts = await apply_plan(session, actor, plan, admin.region_id)
        if counts["errors"]:
            await session.rollback()
            print(f"\n{counts['errors']} error(s) -- ROLLED BACK, nothing was written.")
            return 1
        await session.commit()
        print(f"\n  contacts re-pointed : {counts['contacts_repointed']}")
        print(f"  accounts created    : {counts['accounts_created']}")
        print(f"  leads linked        : {counts['leads_linked']}")
        print(f"  leads renamed       : {counts['leads_renamed']}")
        print("\nCommitted. Every change carries an audit row.")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
