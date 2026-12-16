"""ISO 3166-1 country names -- the ONE server-side country vocabulary.

`accounts.country` held a 2-letter code until 0074 and now holds the FULL NAME
(org, 2026-09-09: "this needs to take full name, everywhere in the
application"). The Dynamics export writes "United States", not "US", and a
2-character column could only refuse that row.

WHY NORMALISE RATHER THAN STORE WHAT ARRIVES
--------------------------------------------
"US", "U.S.", "USA" and "United States" are one country, and a column holding
all four gives you four rows in every group-by, four entries in a filter and an
account list that looks like four markets. Every write funnels through
`canonical_country`, so one spelling wins.

WHY AN UNKNOWN VALUE IS KEPT RATHER THAN REFUSED
------------------------------------------------
A migration must not drop a country because we do not recognise the spelling.
An unrecognised value is trimmed, length-capped and stored AS GIVEN -- visible,
searchable and fixable by a human who knows what it meant. Refusing the row
would lose the whole account over the least important field on it.

This list is the twin of `frontend/src/lib/countries.ts`, which the country
picker reads. `tests/test_country_parity.py` fails if the two drift -- the same
guard `test_agent_activity_label_parity.py` puts on agent labels.
"""

from __future__ import annotations

import re

#: alpha-2 -> the common English short name. Generated from the frontend list.
ISO_3166_1: dict[str, str] = {
    "AF": "Afghanistan",
    "AX": "Åland Islands",
    "AL": "Albania",
    "DZ": "Algeria",
    "AS": "American Samoa",
    "AD": "Andorra",
    "AO": "Angola",
    "AI": "Anguilla",
    "AQ": "Antarctica",
    "AG": "Antigua and Barbuda",
    "AR": "Argentina",
    "AM": "Armenia",
    "AW": "Aruba",
    "AU": "Australia",
    "AT": "Austria",
    "AZ": "Azerbaijan",
    "BS": "Bahamas",
    "BH": "Bahrain",
    "BD": "Bangladesh",
    "BB": "Barbados",
    "BY": "Belarus",
    "BE": "Belgium",
    "BZ": "Belize",
    "BJ": "Benin",
    "BM": "Bermuda",
    "BT": "Bhutan",
    "BO": "Bolivia",
    "BQ": "Bonaire, Sint Eustatius and Saba",
    "BA": "Bosnia and Herzegovina",
    "BW": "Botswana",
    "BV": "Bouvet Island",
    "BR": "Brazil",
    "IO": "British Indian Ocean Territory",
    "BN": "Brunei Darussalam",
    "BG": "Bulgaria",
    "BF": "Burkina Faso",
    "BI": "Burundi",
    "CV": "Cabo Verde",
    "KH": "Cambodia",
    "CM": "Cameroon",
    "CA": "Canada",
    "KY": "Cayman Islands",
    "CF": "Central African Republic",
    "TD": "Chad",
    "CL": "Chile",
    "CN": "China",
    "CX": "Christmas Island",
    "CC": "Cocos (Keeling) Islands",
    "CO": "Colombia",
    "KM": "Comoros",
    "CG": "Congo",
    "CD": "Congo (Democratic Republic)",
    "CK": "Cook Islands",
    "CR": "Costa Rica",
    "CI": "Côte d'Ivoire",
    "HR": "Croatia",
    "CU": "Cuba",
    "CW": "Curaçao",
    "CY": "Cyprus",
    "CZ": "Czechia",
    "DK": "Denmark",
    "DJ": "Djibouti",
    "DM": "Dominica",
    "DO": "Dominican Republic",
    "EC": "Ecuador",
    "EG": "Egypt",
    "SV": "El Salvador",
    "GQ": "Equatorial Guinea",
    "ER": "Eritrea",
    "EE": "Estonia",
    "SZ": "Eswatini",
    "ET": "Ethiopia",
    "FK": "Falkland Islands",
    "FO": "Faroe Islands",
    "FJ": "Fiji",
    "FI": "Finland",
    "FR": "France",
    "GF": "French Guiana",
    "PF": "French Polynesia",
    "TF": "French Southern Territories",
    "GA": "Gabon",
    "GM": "Gambia",
    "GE": "Georgia",
    "DE": "Germany",
    "GH": "Ghana",
    "GI": "Gibraltar",
    "GR": "Greece",
    "GL": "Greenland",
    "GD": "Grenada",
    "GP": "Guadeloupe",
    "GU": "Guam",
    "GT": "Guatemala",
    "GG": "Guernsey",
    "GN": "Guinea",
    "GW": "Guinea-Bissau",
    "GY": "Guyana",
    "HT": "Haiti",
    "HM": "Heard Island and McDonald Islands",
    "VA": "Holy See",
    "HN": "Honduras",
    "HK": "Hong Kong",
    "HU": "Hungary",
    "IS": "Iceland",
    "IN": "India",
    "ID": "Indonesia",
    "IR": "Iran",
    "IQ": "Iraq",
    "IE": "Ireland",
    "IM": "Isle of Man",
    "IL": "Israel",
    "IT": "Italy",
    "JM": "Jamaica",
    "JP": "Japan",
    "JE": "Jersey",
    "JO": "Jordan",
    "KZ": "Kazakhstan",
    "KE": "Kenya",
    "KI": "Kiribati",
    "KP": "Korea (North)",
    "KR": "Korea (South)",
    "KW": "Kuwait",
    "KG": "Kyrgyzstan",
    "LA": "Laos",
    "LV": "Latvia",
    "LB": "Lebanon",
    "LS": "Lesotho",
    "LR": "Liberia",
    "LY": "Libya",
    "LI": "Liechtenstein",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "MO": "Macao",
    "MG": "Madagascar",
    "MW": "Malawi",
    "MY": "Malaysia",
    "MV": "Maldives",
    "ML": "Mali",
    "MT": "Malta",
    "MH": "Marshall Islands",
    "MQ": "Martinique",
    "MR": "Mauritania",
    "MU": "Mauritius",
    "YT": "Mayotte",
    "MX": "Mexico",
    "FM": "Micronesia",
    "MD": "Moldova",
    "MC": "Monaco",
    "MN": "Mongolia",
    "ME": "Montenegro",
    "MS": "Montserrat",
    "MA": "Morocco",
    "MZ": "Mozambique",
    "MM": "Myanmar",
    "NA": "Namibia",
    "NR": "Nauru",
    "NP": "Nepal",
    "NL": "Netherlands",
    "NC": "New Caledonia",
    "NZ": "New Zealand",
    "NI": "Nicaragua",
    "NE": "Niger",
    "NG": "Nigeria",
    "NU": "Niue",
    "NF": "Norfolk Island",
    "MK": "North Macedonia",
    "MP": "Northern Mariana Islands",
    "NO": "Norway",
    "OM": "Oman",
    "PK": "Pakistan",
    "PW": "Palau",
    "PS": "Palestine",
    "PA": "Panama",
    "PG": "Papua New Guinea",
    "PY": "Paraguay",
    "PE": "Peru",
    "PH": "Philippines",
    "PN": "Pitcairn",
    "PL": "Poland",
    "PT": "Portugal",
    "PR": "Puerto Rico",
    "QA": "Qatar",
    "RE": "Réunion",
    "RO": "Romania",
    "RU": "Russia",
    "RW": "Rwanda",
    "BL": "Saint Barthélemy",
    "SH": "Saint Helena, Ascension and Tristan da Cunha",
    "KN": "Saint Kitts and Nevis",
    "LC": "Saint Lucia",
    "MF": "Saint Martin (French part)",
    "PM": "Saint Pierre and Miquelon",
    "VC": "Saint Vincent and the Grenadines",
    "WS": "Samoa",
    "SM": "San Marino",
    "ST": "Sao Tome and Principe",
    "SA": "Saudi Arabia",
    "SN": "Senegal",
    "RS": "Serbia",
    "SC": "Seychelles",
    "SL": "Sierra Leone",
    "SG": "Singapore",
    "SX": "Sint Maarten (Dutch part)",
    "SK": "Slovakia",
    "SI": "Slovenia",
    "SB": "Solomon Islands",
    "SO": "Somalia",
    "ZA": "South Africa",
    "GS": "South Georgia and the South Sandwich Islands",
    "SS": "South Sudan",
    "ES": "Spain",
    "LK": "Sri Lanka",
    "SD": "Sudan",
    "SR": "Suriname",
    "SJ": "Svalbard and Jan Mayen",
    "SE": "Sweden",
    "CH": "Switzerland",
    "SY": "Syria",
    "TW": "Taiwan",
    "TJ": "Tajikistan",
    "TZ": "Tanzania",
    "TH": "Thailand",
    "TL": "Timor-Leste",
    "TG": "Togo",
    "TK": "Tokelau",
    "TO": "Tonga",
    "TT": "Trinidad and Tobago",
    "TN": "Tunisia",
    "TR": "Türkiye",
    "TM": "Turkmenistan",
    "TC": "Turks and Caicos Islands",
    "TV": "Tuvalu",
    "UG": "Uganda",
    "UA": "Ukraine",
    "AE": "United Arab Emirates",
    "GB": "United Kingdom",
    "US": "United States",
    "UM": "United States Minor Outlying Islands",
    "UY": "Uruguay",
    "UZ": "Uzbekistan",
    "VU": "Vanuatu",
    "VE": "Venezuela",
    "VN": "Vietnam",
    "VG": "Virgin Islands (British)",
    "VI": "Virgin Islands (U.S.)",
    "WF": "Wallis and Futuna",
    "EH": "Western Sahara",
    "YE": "Yemen",
    "ZM": "Zambia",
    "ZW": "Zimbabwe",
}

#: Spellings that are neither the canonical name nor an alpha-2 code, but that
#: a real export or a real person writes. Deliberately SHORT: every entry is a
#: form whose meaning is not in doubt. Plain "Korea" is NOT here -- there are
#: two, and guessing which would put an account in the wrong country.
ALIASES: dict[str, str] = {
    "usa": "US",
    "u s a": "US",
    "u s": "US",
    "united states of america": "US",
    "america": "US",
    "uk": "GB",
    "u k": "GB",
    "great britain": "GB",
    "britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "holland": "NL",
    "the netherlands": "NL",
    "uae": "AE",
    "u a e": "AE",
    "ksa": "SA",
    "saudi": "SA",
    "russia": "RU",
    "south korea": "KR",
    # The ISO official names, which is what a Dynamics export writes: the org's
    # own file says "Korea, Republic of". Unambiguous, unlike a bare "Korea" —
    # which stays out precisely because there are two.
    "korea republic of": "KR",
    "republic of korea": "KR",
    "north korea": "KP",
    "korea democratic people s republic of": "KP",
    "ivory coast": "CI",
    # The accent-free spelling every ASCII export writes. Without it the
    # value is kept as given, which is safe but leaves two spellings of
    # one country in the filter -- the exact thing normalising prevents.
    "cote d ivoire": "CI",
    "curacao": "CW",
    "reunion": "RE",
    "saint barthelemy": "BL",
    "aland islands": "AX",
    "czech republic": "CZ",
    "czechia": "CZ",
    "burma": "MM",
    "vietnam": "VN",
    "viet nam": "VN",
    "turkey": "TR",
    "swaziland": "SZ",
    "cape verde": "CV",
    "east timor": "TL",
    "vatican": "VA",
    "palestine": "PS",
    "syria": "SY",
    "laos": "LA",
    "brunei": "BN",
    "bolivia": "BO",
    "venezuela": "VE",
    "iran": "IR",
    "tanzania": "TZ",
    "moldova": "MD",
    "macedonia": "MK",
    "north macedonia": "MK",
    "bosnia": "BA",
    "dr congo": "CD",
    "drc": "CD",
    "democratic republic of congo": "CD",
}

#: `accounts.country` is String(100) since 0074 -- long enough for every name
#: on the list with room for an unrecognised value.
COUNTRY_MAX = 100

#: Anything that is not a letter, digit, apostrophe or accented letter becomes
#: a space, so "U.S.A." and "u s a" are one lookup.
_PUNCT = re.compile(r"[^a-z0-9'\u00c0-\u024f]+")
_SPACE = re.compile(r"\s+")


def _key(raw: str) -> str:
    """Lower-cased, punctuation-stripped, single-spaced.

    Accents are NOT folded: stripping diacritics merges names that differ by
    more than accents in some languages, so the alias list carries the few
    spellings that actually turn up instead of a blanket transformation.
    """
    return _SPACE.sub(" ", _PUNCT.sub(" ", raw.strip().lower())).strip()


#: Keyed through `_key`, NOT `name.lower()`. "Guinea-Bissau" normalises its
#: hyphen to a space, so a raw-lowered key could never be hit. This was masked
#: here: an unrecognised value is returned AS GIVEN, so the answer looked right
#: while the lookup never matched — and it would have diverged the moment the
#: input differed in case ("GUINEA-BISSAU").
_BY_NAME = {_key(name): code for code, name in ISO_3166_1.items()}

def canonical_country(raw: str | None) -> str | None:
    """One country, one spelling -- or the value as given when unrecognised.

    Accepts an alpha-2 code ("US"), the canonical name ("United States") or a
    known alias ("USA", "U.S.", "England"), and returns the canonical FULL
    NAME.

    Blank or None -> None: a country nobody stated is ABSENT, not the string
    "unknown", so it never becomes its own value in a filter.
    """
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    key = _key(txt)
    if len(key) == 2 and key.upper() in ISO_3166_1:
        return ISO_3166_1[key.upper()]
    hit = _BY_NAME.get(key) or ALIASES.get(key)
    if hit is not None:
        return ISO_3166_1[hit]
    # Unrecognised: kept, never dropped. Capped at the column width so the
    # database is never the thing that refuses an import.
    return txt[:COUNTRY_MAX]


def country_names() -> list[str]:
    """Every canonical name, alphabetical -- the vocabulary a picker offers."""
    return sorted(ISO_3166_1.values())
