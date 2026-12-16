"""Generate four SAMPLE D365-shaped .xlsx files for verifying the importer.

Synthetic data, real SHAPE. The point is to exercise the importer against the
things that actually break — not to look tidy:

  * the genuine Dynamics 365 display names, including the three
    `(Do Not Modify)` system columns whose leading parenthetical used to be
    stripped, turning `(Do Not Modify) Account` into an exact alias for the
    company NAME and proposing a GUID as it;
  * a `veryHidden` second worksheet, which is what D365 actually ships, so
    sheet selection is exercised rather than assumed;
  * real date and money number formats rather than pre-stringified cells;
  * the proportions from the org's own files — 58% of contacts with no company,
    10% with no email, 32% of leads with no parent account, a won/lost/open mix
    on opportunities, and an Actual Revenue that DISAGREES with Expected TCV;
  * the cross-file links: every contact, lead and opportunity that names a
    company names one that exists in the accounts sheet, plus a few that
    deliberately do not, so refusals can be seen too.

FILLED IN for the local dev StaffMind, so the paths that need a real record to point
at are exercised rather than skipped:

  * `Owner` resolves to a real active user. Left blank it would still import --
    accounts and contacts unowned, leads and opportunities falling to the
    uploader -- but then owner resolution is never tested.
  * `Region` uses real region CODES, so region resolution runs instead of
    falling back to the importer's own.
  * `Industry` uses names from the real catalogue, and `Service offering` real
    offerings, so both resolve instead of landing in a find-or-create bucket.

Change the four constants below for a different environment. They are checked
at generation time only in the sense that a wrong value produces a visible
refusal on import, which is the honest failure -- nothing is silently dropped.

Run:  python scripts/make_sample_d365_files.py [out_dir]
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

# D365 writes dates as real dates and money as real numbers. Stringifying them
# here would test a file nobody exports.
DATE_FMT = "dd/mm/yyyy"
MONEY_FMT = '#,##0.00'

# ---- environment: the four things that must name REAL records to resolve ----
#
# A wrong value here is not silent -- an unknown owner is reported, an unknown
# region refuses the row, an unknown industry imports as none and an unknown
# offering lands under "Imported - Unspecified". But then the file stops
# testing the thing it was meant to test, so these are stated in one place.
OWNER_EMAIL = "sales.rep.dev@pinacca.com"
REGIONS = ("US", "IN-AS", "ME", "AU")
OFFERINGS = ("Cloud", "Integration", "Artchestra")

# Stable ids so a re-run of the generator produces the SAME keys — which is
# what makes "import it twice and nothing is created" testable.
def _guid(prefix: str, n: int) -> str:
    return f"{prefix}-0000-4000-8000-{n:012d}"


# Names chosen to collide with NOTHING — no test fixture, no seeded record.
# The first draft used "Ridgeline Manufacturing", which
# `test_import_field_coverage_live.py` also uses and queries with `.one()`; the
# moment these files were imported for real, that test broke on a duplicate
# name. Sample data lands in the same dev database as the suite, so a sample
# company sharing a fixture's name is a trap for whoever runs the tests next.
#: How many rows each file gets. Over 100 so the import is a real exercise --
#: pagination, the review queue, and the reconciliation all behave differently
#: at 100 rows than at 12 -- and deliberately OVER the everyday 1,000-row cap
#: nowhere, so a plain import still works without declaring a source system.
ROWS = {"account": 120, "contact": 260, "lead": 140, "opportunity": 180}

#: Stems combined into company names. 12 x 10 = 120 distinct companies, which
#: is where the account count comes from -- names are GENERATED rather than
#: listed so the file can grow without a human inventing 120 of them badly.
_STEMS = [
    "Brackwater", "Tessellate", "Pinebrook", "Havelock", "Sunhollow",
    "Cobblestone", "Wrenfield", "Latticework", "Osprey", "Quarrystone",
    "Lanternhouse", "Ironvale",
]
_SUFFIXES = [
    "Industries", "Logistics", "Foods", "Systems", "Energy",
    "Retail Group", "Medical", "Freight", "Chemical Works", "Hotels",
]

# Names chosen to appear NOWHERE else in the repo — no test fixture, no seed.
# The first pool used common names (Dana, Priya, Ravi, Sam...), and once these
# files were imported for real they collided with test fixtures twice: a
# generated "Ravi Raman" won a lookup that meant the test's own "Ravi Kalaga",
# and "Ridgeline Manufacturing" broke three others. Sample data lands in the
# same dev database as the suite, so a sample person sharing a fixture's name
# is a trap for whoever runs the tests next.
_FIRST = [
    "Alaric", "Brixon", "Caelum", "Dorsey", "Everly", "Fenwick", "Gilda",
    "Harlow", "Isolde", "Jarrah", "Kelvyn", "Linnea", "Merrick", "Novella",
    "Orsen", "Perrin", "Quilla", "Rowena", "Sabra", "Thane", "Ursa",
    "Vesper", "Wynne", "Xanthe", "Yarrow", "Ansel", "Bryony", "Corwin",
    "Delphine", "Emrys",
]
_LAST = [
    "Ashcombe", "Brambury", "Calderwick", "Dunmore", "Eastleigh", "Fenmoor",
    "Glassbrook", "Hartwell", "Inglethorpe", "Jessop", "Kirkbride",
    "Longmire", "Marchetti", "Northcott", "Ollerton", "Pennington",
    "Quarles", "Ravensdale", "Stillwell", "Thornbury", "Underhill",
    "Vansittart", "Wrenshall", "Yardley", "Ziegler", "Bellhaven",
    "Cranmere", "Draycott", "Elmsworth", "Foxbridge",
]

#: The company that is deliberately NOT in the accounts file, so refusals can
#: be seen working. Named unmistakably: nobody should have to wonder whether a
#: refusal is a bug.
GHOST = "Definitely Not Our Customer Ltd"


def _company(i: int) -> str:
    """A stable company name for index i. Deterministic, so a re-run of the
    generator produces the same names and the same source ids -- which is what
    makes "import it twice and nothing is created" testable."""
    stem = _STEMS[i % len(_STEMS)]
    suffix = _SUFFIXES[(i // len(_STEMS)) % len(_SUFFIXES)]
    return f"{stem} {suffix}"


def _person(i: int) -> tuple[str, str]:
    return _FIRST[i % len(_FIRST)], _LAST[(i // 7) % len(_LAST)]


def _sheet(wb: Workbook, title: str, headers: list[str]) -> Worksheet:
    ws = wb.active
    ws.title = title
    ws.append(headers)
    return ws


def _finish(wb: Workbook, path: Path) -> None:
    """Add the hidden metadata sheet D365 ships, then save.

    `veryHidden` is not merely hidden: it does not appear in Excel's unhide
    list. The importer picks `sheetnames[0]`, which follows workbook order and
    so lands on the visible sheet -- this is here so that keeps being true.
    """
    meta = wb.create_sheet("Sheet2")
    meta.append(["Dynamics 365 export metadata - not imported"])
    meta.sheet_state = "veryHidden"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    print(f"  wrote {path} ({ws_rows(wb)} data rows)")


def ws_rows(wb: Workbook) -> int:
    """Data rows on the VISIBLE sheet, for the generator's own output."""
    return max(0, wb[wb.sheetnames[0]].max_row - 1)


CITIES = [
    ("Akron", "Ohio", "44301", "+1 330 555 %04d"),
    ("Rotterdam", "South Holland", "3088 HH", "+31 10 555 %04d"),
    ("Norwich", "Norfolk", "NR1 3PL", "+44 1603 555 %04d"),
    ("London", "", "WC1R 5AZ", "+44 20 555 %04d"),
    ("Austin", "Texas", "78701", "+1 512 555 %04d"),
    ("Seattle", "Washington", "98101", "+1 206 555 %04d"),
    ("Boston", "Massachusetts", "02110", "+1 617 555 %04d"),
    ("Dublin", "", "D02 XE80", "+353 1 555 %04d"),
    ("Miami", "Florida", "33122", "+1 305 555 %04d"),
    ("Dusseldorf", "NRW", "40210", "+49 211 555 %04d"),
]

INDUSTRIES = [
    "Manufacturing", "Logistics & Transportation", "Food & Beverage",
    "Legal Services", "Energy & Utilities", "Retail", "Healthcare",
    "Information Technology", "Chemicals", "Hospitality & Travel",
]


def accounts(out: Path) -> None:
    n = ROWS["account"]
    wb = Workbook()
    ws = _sheet(wb, "Accounts", [
        "(Do Not Modify) Account",
        "(Do Not Modify) Row Checksum",
        "(Do Not Modify) Modified On",
        "Account Name",
        "Main Phone",
        "Address 1: Street 1",
        "Address 1: City",
        "Address 1: State/Province",
        "Address 1: ZIP/Postal Code",
        "Industry",
        "Owner",
        "Status",
        "Region",
        "Currency",
    ])
    for i in range(1, n + 1):
        city, state, zipc, phone_fmt = CITIES[i % len(CITIES)]
        # Every 9th company has no phone: real exports are patchy, and a file
        # where every cell is filled tests none of the blank-handling.
        phone = "" if i % 9 == 0 else phone_fmt % (100 + i)
        ws.append([
            _guid("acct", i), f"chk{i:04d}", date(2026, 8, 1 + (i % 28)),
            _company(i - 1),
            phone,
            f"{100 + i} {['Foundry Way', 'Mill Lane', 'Pike Street', 'Cargo Road'][i % 4]}",
            city, state, zipc,
            INDUSTRIES[i % len(INDUSTRIES)],
            OWNER_EMAIL,
            "Active",    # refused with a reason: no importable status field
            # Rotated across the org's real regions so the import lands a
            # spread rather than everything in one -- and so region
            # RESOLUTION runs instead of the blank fallback.
            REGIONS[i % len(REGIONS)],
            "USD",       # refused with a reason: no currency field on Account
        ])
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.number_format = DATE_FMT
    _finish(wb, out / "D365 Accounts (sample).xlsx")


def contacts(out: Path) -> None:
    """Reproduces the org's real proportions rather than a tidy file.

    Of the 3,044 real contacts: 58% carry no Company Name and 10% no email.
    Both must IMPORT, and both are the rows a tidy fixture would never
    contain -- so the shares are applied deterministically here by row index.
    """
    n = ROWS["contact"]
    wb = Workbook()
    ws = _sheet(wb, "Contacts", [
        "(Do Not Modify) Contact",
        "(Do Not Modify) Row Checksum",
        "(Do Not Modify) Modified On",
        "Full Name",
        "First Name",
        "Middle Name",
        "Last Name",
        "Business Phone",
        "Email",
        "Company Name",
        "Status",
        "Created By",
        "Owner",
        "Industry (Company Name)",
    ])
    for i in range(1, n + 1):
        first, last = _person(i - 1)
        # 58% with no company (i % 12 >= 5), matching the real file.
        no_company = (i % 12) >= 5
        # A handful name the GHOST company instead of nothing at all: those
        # import UNLINKED too, and the dropped name is audited. Kept small and
        # separate from the blank ones because they are a different fact.
        ghost = i % 40 == 0
        company = "" if no_company else (GHOST if ghost else _company(i % ROWS["account"]))
        # 10% with no email.
        email = "" if i % 10 == 0 else (
            f"{first.lower()}.{last.lower()}{i}@"
            f"{'example' if no_company else _company(i % ROWS['account']).split()[0].lower()}.test"
        )
        phone = "" if i % 7 == 0 else f"+1 415 555 {1000 + i:04d}"
        ws.append([
            _guid("cont", i), f"chk{i:04d}", date(2026, 7, 1 + (i % 28)),
            f"{first} {last}", first, "", last, phone, email, company,
            "Active", "System Administrator", OWNER_EMAIL,
            INDUSTRIES[i % len(INDUSTRIES)],
        ])
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.number_format = DATE_FMT
    _finish(wb, out / "D365 Contacts (sample).xlsx")


#: The Dynamics leads view, exactly as it exports. ONE list, because two files
#: are generated from it and a header that drifted between them would test a
#: sheet nobody has.
LEAD_HEADERS = [
    "(Do Not Modify) Lead",
    "(Do Not Modify) Row Checksum",
    "(Do Not Modify) Modified On",
    "Topic",
    "Name",
    "First Name",
    "Last Name",
    "Company Name",
    "Parent Account for lead",
    "Parent Contact for lead",
    "Status Reason",
    "Customer Need",
    "Owner",
    "Sales Person",
    "Qualified By",
    "Account Relationship Type",
    "Referring Entity",
    "Lead Source",
    "Region",
    "Currency",
    "Est. Value",
]


def leads(out: Path) -> None:
    """32% of the real leads have no Parent Account -- the net-new-company
    branch (rule 11), which must be complete on its own rather than
    half-importing."""
    n = ROWS["lead"]
    wb = Workbook()
    ws = _sheet(wb, "Leads", LEAD_HEADERS)
    # Every real Dynamics "Status Reason" value, cycled -- including the five
    # that used to REFUSE the row outright.
    STATUSES = [
        "New", "Attempting to Contact", "Interested", "Qualified",
        "Contacted", "Lost", "Cannot Contact", "No Longer Interested",
        "Canceled", "Disqualified", "Open",
    ]
    # D365's Lead Source is an option set, not free text, so the distinct
    # values are few — which is what makes find-or-create safe here. MOSTLY
    # EMPTY, matching the org's real export: the blanks are the rows that fall
    # back to the file-wide Source, and they are the majority.
    SOURCES = [
        "", "", "", "", "", "", "",          # 7 of 10 blank
        "Trade Show", "Web", "Employee Referral",
    ]
    TOPICS = [
        "Plant retrofit enquiry", "Cold chain expansion", "ERP replacement",
        "Analytics pilot", "Compliance reporting", "Freight visibility",
        "Store refit", "Solar portfolio review", "Rail telemetry",
        "Bakery rollout",
    ]
    # The shape that matters most in the real export: a Dynamics "Topic" is
    # often a CATEGORY, so hundreds of leads share one. 151 are called "AI",
    # 64 "Microservices", 61 "Imagine23 Booth List". A lead's name is unique
    # org-wide, so on the bare topic only the FIRST of each could ever import.
    # Every third row here carries one of these, so the composition
    # ("AI" -> "AI - Patti Kolodziejczyk") is visible before you run the real
    # file, alongside the two thirds whose topic is already distinct and is
    # therefore kept exactly as written.
    SHARED_TOPICS = [
        "AI", "Microservices", "Imagine23 Booth List",
        "Digital Transformation",
    ]
    for i in range(1, n + 1):
        first, last = _person(i * 3 - 1)
        # 32% net-new: no parent account, so they carry their own company and
        # their own region (there is no account to inherit one from).
        net_new = (i % 25) < 8
        account = "" if net_new else _company(i % ROWS["account"])
        company = f"{last} {['Holdings', 'Trading', 'Partners', 'Group'][i % 4]}" if net_new else account
        # 43% of the real leads name no Parent Contact.
        contact = "" if (i % 7) < 3 else f"{first} {last}"
        ws.append([
            _guid("lead", i), f"chk{i:04d}", date(2026, 8, 1 + (i % 28)),
            SHARED_TOPICS[(i // 3) % len(SHARED_TOPICS)] if i % 3 == 0
            else f"{TOPICS[i % len(TOPICS)]} {i}",
            f"{first} {last}",
            first,
            last,
            company,
            account,
            contact,
            STATUSES[i % len(STATUSES)],
            f"Needs {TOPICS[i % len(TOPICS)].lower()} across {2 + (i % 8)} sites.",
            OWNER_EMAIL,
            "", "", "", "",  # Sales Person / Qualified By / rel type / referrer
            SOURCES[i % len(SOURCES)],
            REGIONS[i % len(REGIONS)] if net_new else "",
            "" if i % 6 == 0 else ["USD", "EUR", "GBP", "INR"][i % 4],
            "" if i % 11 == 0 else 25000 + (i * 3700) % 600000,
        ])
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.number_format = DATE_FMT
    for row in ws.iter_rows(min_row=2, min_col=21, max_col=21):
        for cell in row:
            cell.number_format = MONEY_FMT
    _finish(wb, out / "D365 Leads (sample).xlsx")


def lead_topic_collisions(out: Path) -> None:
    """A leads sheet built ENTIRELY out of repeated Topics, to watch the
    composition work (and to watch where it honestly cannot help).

    The four sample files carry the real file's PROPORTIONS. This one carries
    the real file's HARDEST CASE and nothing else: in the org's own export 151
    leads are called "AI", 64 "Microservices" and 61 "Imagine23 Booth List",
    because a Dynamics Topic is a category and was never meant to name one
    lead. Lead names are unique org-wide here, so on the bare Topic only the
    first of each could import.

    Every row states its own expected outcome in `Customer Need`, which maps to
    the lead's description -- so after importing you can read what SHOULD have
    happened on the record itself and compare it with what did, instead of
    holding a legend in your head. Source ids use their own `lcol` prefix and
    every topic is one this StaffMind does not hold, so nothing here collides with an
    earlier import: what you see held is held by THIS file.

    The five groups are the five distinct behaviours, including the two that
    are refusals:

      A  same topic, different people          -> all import, anchored on the person
      B  same topic, SAME person               -> held; that is one lead, not two
      C  same topic, no person at all          -> anchored on the company
      D  same topic, person named only as an
         existing contact                      -> anchored on that contact
      E  a topic that stands alone             -> stored EXACTLY as written
    """
    wb = Workbook()
    ws = _sheet(wb, "Leads", LEAD_HEADERS)

    # (topic, first, last, company, is_existing_account, parent_contact,
    #  status, source, note)
    ROWS: list[tuple[str, str, str, str, bool, str, str, str, str]] = []

    # ---- A. one topic, ten people. The shape of the real problem.
    A_PEOPLE = [
        ("Marisol", "Okonkwo", "Brackwater Industries", True),
        ("Teodor", "Vasilenko", "Tessellate Logistics", True),
        ("Nadia", "Kirchner", "Pinebrook Foods", True),
        ("Ephraim", "Sandoval", "Havelock Systems", True),
        ("Wren", "Halloway", "Sunhollow Energy", True),
        ("Bastian", "Achterberg", "Kettleby Provisions", False),
        ("Ines", "Marchand", "Halvern Dairies", False),
        ("Callum", "Fitzhugh", "Stiles Brothers Timber", False),
        ("Zora", "Petrov", "Marlow and Vane Freight", False),
        ("Hollis", "Wexford", "Kettleby Provisions", False),
    ]
    for first, last, company, existing in A_PEOPLE:
        ROWS.append((
            "AI", first, last, company, existing, "", "New", "",
            f"A: expect this lead to be named 'AI — {first} {last}'.",
        ))

    # ---- B. the same topic AND the same person. A duplicate, and it should be
    # held as one -- the composition disambiguates, it does not manufacture
    # difference.
    ROWS += [
        ("Microservices", "Ines", "Marchand", "Brackwater Industries", True, "",
         "Interested", "Web",
         "B: expect 'Microservices — Ines Marchand'."),
        ("Microservices", "Callum", "Fitzhugh", "Tessellate Logistics", True, "",
         "New", "",
         "B: expect 'Microservices — Callum Fitzhugh'."),
        ("Microservices", "Ines", "Marchand", "Brackwater Industries", True, "",
         "New", "",
         "B: expect HELD as a duplicate of the first row -- same topic, same "
         "person, same company."),
        ("Microservices", "Ines", "Marchand", "Pinebrook Foods", True, "",
         "New", "",
         "B: expect HELD too, and this is the honest limit: the anchor is the "
         "PERSON, so the same person at a second company composes to the same "
         "name. Two real leads for one person need distinct topics."),
        ("Microservices", "Zora", "Petrov", "Havelock Systems", True, "",
         "Contacted", "",
         "B: expect 'Microservices — Zora Petrov'."),
    ]

    # ---- C. one topic, NO person on any row -- a booth scan list where only
    # the company was captured. The company is the fallback anchor.
    C_COMPANIES = [
        ("Brackwater Industries", True,
         "C: expect 'Imagine23 Booth List — Brackwater Industries'."),
        ("Tessellate Logistics", True,
         "C: expect 'Imagine23 Booth List — Tessellate Logistics'."),
        ("Brackwater Industries", True,
         "C: expect HELD -- same topic, same company, and no person to tell "
         "the two apart."),
        ("Kettleby Provisions", False,
         "C: expect composed on a NET-NEW company, which needs no account."),
        ("Osprey Freight", True,
         "C: expect 'Imagine23 Booth List — Osprey Freight'."),
        ("Cobblestone Medical", True,
         "C: expect 'Imagine23 Booth List — Cobblestone Medical'."),
    ]
    for company, existing, note in C_COMPANIES:
        ROWS.append((
            "Imagine23 Booth List", "", "", company, existing, "",
            "New", "Trade Show", note,
        ))

    # ---- D. the person is named only as an EXISTING contact (Dynamics'
    # "Parent Contact for lead" -- 43% blank in the real file, real where set).
    ROWS += [
        ("Digital Transformation", "", "", "Brackwater Retail Group", True,
         "Anders Moreau", "New", "",
         "D: expect 'Digital Transformation — Anders Moreau' -- anchored on "
         "the existing contact, who really is on this account."),
        ("Digital Transformation", "", "", "Tessellate Energy", True,
         "Anya Adeyemi", "Interested", "",
         "D: expect 'Digital Transformation — Anya Adeyemi'."),
        ("Digital Transformation", "", "", "Tessellate Hotels", True,
         "Anya Bell", "New", "Employee Referral",
         "D: expect 'Digital Transformation — Anya Bell'."),
        ("Digital Transformation", "", "", "Wrenfield Retail Group", True, "",
         "New", "",
         "D: no person of any kind, so expect the COMPANY: 'Digital "
         "Transformation — Wrenfield Retail Group'."),
    ]

    # ---- E. topics that stand alone. THE CONTROL GROUP, and the boundary that
    # matters most: a subject nobody else claims is stored exactly as written.
    # Composing these would rewrite the subjects of every ordinary importer.
    ROWS += [
        ("Quarry telemetry upgrade", "Sabine", "Toussaint",
         "Sunhollow Energy", True, "", "New", "",
         "E: unique topic -- expect it stored EXACTLY as written, with no name "
         "appended."),
        ("Bindery line automation", "Rafferty", "Lindqvist",
         "Halvern Dairies", False, "", "New", "Web",
         "E: unique topic on a net-new company -- expect no composition."),
        ("Harbour crane retrofit", "", "", "Osprey Freight", True, "",
         "Contacted", "",
         "E: unique topic and no person at all -- expect no composition."),
        ("Vineyard irrigation pilot", "Delphine", "Aubert",
         "Cobblestone Medical", True, "", "Disqualified", "",
         "E: unique topic, and a disqualified lifecycle -- expect the lead "
         "closed, not refused."),
        (
            "Multi-site warehouse control tower with cold chain telemetry and "
            "predictive replenishment across the northern distribution network",
            "Xiomara", "Vandersteen", "Pinebrook Foods", True, "", "New", "",
            "E: a very long topic, repeated on the next row -- expect both "
            "composed and both under the 500-character limit.",
        ),
        (
            "Multi-site warehouse control tower with cold chain telemetry and "
            "predictive replenishment across the northern distribution network",
            "Quentin", "Blackwood", "Havelock Systems", True, "", "New", "",
            "E: the second long-topic row -- expect a different composed name, "
            "not a duplicate.",
        ),
    ]

    for i, (topic, first, last, company, existing, contact, status, source, note) in enumerate(
        ROWS, start=1,
    ):
        ws.append([
            _guid("lcol", i), f"chk{i:04d}", date(2026, 9, 1 + (i % 28)),
            topic,
            f"{first} {last}".strip(),
            first,
            last,
            company,
            company if existing else "",
            contact,
            status,
            note,
            OWNER_EMAIL,
            "", "", "", "",   # Sales Person / Qualified By / rel type / referrer
            source,
            # A net-new company has no account to inherit a region from, so it
            # carries its own. An existing-account row leaves it blank on
            # purpose: the account's region is the right answer and the
            # importer should not need telling.
            REGIONS[i % len(REGIONS)] if not existing else "",
            "",               # Currency blank: NULL means "inherit at convert"
            40000 + (i * 6100) % 250000,
        ])
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.number_format = DATE_FMT
    for row in ws.iter_rows(min_row=2, min_col=21, max_col=21):
        for cell in row:
            cell.number_format = MONEY_FMT
    _finish(wb, out / "D365 Leads (topic collisions).xlsx")


def opportunities(out: Path) -> None:
    """The org's real outcome mix: 267 Lost / 144 Won / 75 Open of 486, and
    141 rows carrying a non-zero Actual Revenue.

    The won rows are the point. A third of them close at a figure that
    DISAGREES with Expected TCV, and some close in a LATER quarter than
    expected -- which is the attribution case: dated from the expected close
    they would file revenue in the wrong period.
    """
    n = ROWS["opportunity"]
    wb = Workbook()
    ws = _sheet(wb, "Opportunities", [
        "(Do Not Modify) Opportunity",
        "(Do Not Modify) Row Checksum",
        "(Do Not Modify) Modified On",
        "Topic",
        "Potential Customer",
        "Email Address",
        "Est. Close Date",
        "Expected TCV",
        "Rating",
        "Probability",
        "Status",
        "Actual Close Date",
        "Actual Revenue",
        "Owner",
        "Service Offering",
        "Currency",
    ])
    TOPICS = [
        "Plant modernisation", "Cold chain phase", "Analytics pilot",
        "Legal ops platform", "Theatre scheduling", "Freight visibility",
        "Retrofit phase two", "Solar O&M portfolio", "ERP replacement",
        "Port automation",
    ]
    RATINGS = ["Hot", "Warm", "Cold"]
    for i in range(1, n + 1):
        # 55% lost / 30% won / 15% open, close to the org's own mix.
        slot = i % 20
        if slot < 11:
            status, rating, prob = "Lost", RATINGS[i % 3], 0
        elif slot < 17:
            status, rating, prob = "Won", "Hot", 100
        else:
            status, rating, prob = "Open", RATINGS[i % 3], 25 + (i % 4) * 20

        tcv = 40000 + (i * 8300) % 900000
        est_close = date(2026, 1 + (i % 12), 1 + (i % 28))
        actual_close = ""
        actual_rev = ""
        if status in ("Won", "Lost"):
            # Some close in a LATER month than expected -- the attribution case.
            month = 1 + ((i + (3 if i % 3 == 0 else 0)) % 12)
            actual_close = date(2026, month, 1 + ((i + 5) % 28))
        if status == "Won":
            # A third close at a DIFFERENT figure from the estimate; the rest
            # land on it. Both cases have to be visible in the grid.
            if i % 3 == 0:
                actual_rev = int(tcv * (0.82 if i % 2 else 1.14))
            else:
                actual_rev = tcv
        ws.append([
            _guid("oppo", i), f"chk{i:04d}", date(2026, 8, 1 + (i % 28)),
            f"{TOPICS[i % len(TOPICS)]} {i}",
            # A handful name the GHOST company: an opportunity MUST have a
            # customer (account_id is NOT NULL), so these are refused -- which
            # is the honest way to see a refusal.
            GHOST if i % 45 == 0 else _company(i % ROWS["account"]),
            "",   # Email Address -- refused with a reason (no field for it)
            est_close, tcv, rating, prob, status,
            actual_close, actual_rev,
            OWNER_EMAIL,
            OFFERINGS[i % len(OFFERINGS)],
            ["USD", "EUR", "GBP"][i % 3],
        ])
    for col in (3, 7, 12):
        for row in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            for cell in row:
                cell.number_format = DATE_FMT
    for col in (8, 13):
        for row in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            for cell in row:
                cell.number_format = MONEY_FMT
    _finish(wb, out / "D365 Opportunities (sample).xlsx")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample_imports")
    print(f"Generating sample D365 files into {out}/")
    accounts(out)
    contacts(out)
    leads(out)
    lead_topic_collisions(out)
    opportunities(out)
    print(
        "\nImport order matters: Accounts, then Contacts, then Leads, then "
        "Opportunities.\nSet 'Source system' to  dynamics  on each one to make "
        "the import re-runnable."
    )


if __name__ == "__main__":
    main()
