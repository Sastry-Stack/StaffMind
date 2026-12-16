"""ISO 4217 codes and names -- the ONE server-side currency vocabulary.

Dynamics exports the currency's DISPLAY NAME, not its code: the org's sheets
say "US Dollar". Every currency column in this schema is 3 characters
(`leads.currency` is `CHAR(3)`, `opportunities.tcv_currency` is `String(3)`),
so on 2026-09-09 the leads import died 486 rows deep with

    StringDataRightTruncationError: value too long for type character(3)

and the OPPORTUNITY path was worse: it did `[:3].upper()`, which does not fail
-- it stores **"US "** as the currency and files the deal in a currency that
does not exist. A silent wrong currency in the revenue book is the kind of
defect nobody finds until a total is wrong.

So a currency arrives as a code OR a name and leaves as a code.

WHY AN UNRECOGNISED VALUE IS REFUSED, UNLIKE A COUNTRY
------------------------------------------------------
`countries.canonical_country` keeps what it cannot recognise, because a country
is a label on an account. A currency is a UNIT: it is what makes 250,000 mean
something. Keeping an unreadable one would either store garbage in three
characters or drop the unit while keeping the number -- and a number whose unit
was quietly discarded is worse than a refused row, because it still sums.

This list is the twin of `frontend/src/lib/currencies.ts`, which the currency
pickers read. `tests/test_currency_parity.py` fails if the two drift.
"""

from __future__ import annotations

import re

#: alpha-3 -> the common English name. Generated from the frontend list.
ISO_4217: dict[str, str] = {
    "AED": "UAE Dirham",
    "AFN": "Afghan Afghani",
    "ALL": "Albanian Lek",
    "AMD": "Armenian Dram",
    "ANG": "Netherlands Antillean Guilder",
    "AOA": "Angolan Kwanza",
    "ARS": "Argentine Peso",
    "AUD": "Australian Dollar",
    "AWG": "Aruban Florin",
    "AZN": "Azerbaijani Manat",
    "BAM": "Bosnia-Herzegovina Convertible Mark",
    "BBD": "Barbadian Dollar",
    "BDT": "Bangladeshi Taka",
    "BGN": "Bulgarian Lev",
    "BHD": "Bahraini Dinar",
    "BIF": "Burundian Franc",
    "BMD": "Bermudan Dollar",
    "BND": "Brunei Dollar",
    "BOB": "Bolivian Boliviano",
    "BRL": "Brazilian Real",
    "BSD": "Bahamian Dollar",
    "BTN": "Bhutanese Ngultrum",
    "BWP": "Botswanan Pula",
    "BYN": "Belarusian Ruble",
    "BZD": "Belize Dollar",
    "CAD": "Canadian Dollar",
    "CDF": "Congolese Franc",
    "CHF": "Swiss Franc",
    "CLP": "Chilean Peso",
    "CNY": "Chinese Yuan",
    "COP": "Colombian Peso",
    "CRC": "Costa Rican Colón",
    "CUP": "Cuban Peso",
    "CVE": "Cape Verdean Escudo",
    "CZK": "Czech Koruna",
    "DJF": "Djiboutian Franc",
    "DKK": "Danish Krone",
    "DOP": "Dominican Peso",
    "DZD": "Algerian Dinar",
    "EGP": "Egyptian Pound",
    "ERN": "Eritrean Nakfa",
    "ETB": "Ethiopian Birr",
    "EUR": "Euro",
    "FJD": "Fijian Dollar",
    "FKP": "Falkland Islands Pound",
    "GBP": "British Pound",
    "GEL": "Georgian Lari",
    "GHS": "Ghanaian Cedi",
    "GIP": "Gibraltar Pound",
    "GMD": "Gambian Dalasi",
    "GNF": "Guinean Franc",
    "GTQ": "Guatemalan Quetzal",
    "GYD": "Guyanaese Dollar",
    "HKD": "Hong Kong Dollar",
    "HNL": "Honduran Lempira",
    "HRK": "Croatian Kuna",
    "HTG": "Haitian Gourde",
    "HUF": "Hungarian Forint",
    "IDR": "Indonesian Rupiah",
    "ILS": "Israeli New Shekel",
    "INR": "Indian Rupee",
    "IQD": "Iraqi Dinar",
    "IRR": "Iranian Rial",
    "ISK": "Icelandic Króna",
    "JMD": "Jamaican Dollar",
    "JOD": "Jordanian Dinar",
    "JPY": "Japanese Yen",
    "KES": "Kenyan Shilling",
    "KGS": "Kyrgystani Som",
    "KHR": "Cambodian Riel",
    "KMF": "Comorian Franc",
    "KPW": "North Korean Won",
    "KRW": "South Korean Won",
    "KWD": "Kuwaiti Dinar",
    "KYD": "Cayman Islands Dollar",
    "KZT": "Kazakhstani Tenge",
    "LAK": "Laotian Kip",
    "LBP": "Lebanese Pound",
    "LKR": "Sri Lankan Rupee",
    "LRD": "Liberian Dollar",
    "LSL": "Lesotho Loti",
    "LYD": "Libyan Dinar",
    "MAD": "Moroccan Dirham",
    "MDL": "Moldovan Leu",
    "MGA": "Malagasy Ariary",
    "MKD": "Macedonian Denar",
    "MMK": "Myanmar Kyat",
    "MNT": "Mongolian Tugrik",
    "MOP": "Macanese Pataca",
    "MRU": "Mauritanian Ouguiya",
    "MUR": "Mauritian Rupee",
    "MVR": "Maldivian Rufiyaa",
    "MWK": "Malawian Kwacha",
    "MXN": "Mexican Peso",
    "MYR": "Malaysian Ringgit",
    "MZN": "Mozambican Metical",
    "NAD": "Namibian Dollar",
    "NGN": "Nigerian Naira",
    "NIO": "Nicaraguan Córdoba",
    "NOK": "Norwegian Krone",
    "NPR": "Nepalese Rupee",
    "NZD": "New Zealand Dollar",
    "OMR": "Omani Rial",
    "PAB": "Panamanian Balboa",
    "PEN": "Peruvian Sol",
    "PGK": "Papua New Guinean Kina",
    "PHP": "Philippine Peso",
    "PKR": "Pakistani Rupee",
    "PLN": "Polish Zloty",
    "PYG": "Paraguayan Guarani",
    "QAR": "Qatari Riyal",
    "RON": "Romanian Leu",
    "RSD": "Serbian Dinar",
    "RUB": "Russian Ruble",
    "RWF": "Rwandan Franc",
    "SAR": "Saudi Riyal",
    "SBD": "Solomon Islands Dollar",
    "SCR": "Seychellois Rupee",
    "SDG": "Sudanese Pound",
    "SEK": "Swedish Krona",
    "SGD": "Singapore Dollar",
    "SHP": "Saint Helena Pound",
    "SLE": "Sierra Leonean Leone",
    "SOS": "Somali Shilling",
    "SRD": "Surinamese Dollar",
    "SSP": "South Sudanese Pound",
    "STN": "São Tomé & Príncipe Dobra",
    "SVC": "Salvadoran Colón",
    "SYP": "Syrian Pound",
    "SZL": "Swazi Lilangeni",
    "THB": "Thai Baht",
    "TJS": "Tajikistani Somoni",
    "TMT": "Turkmenistani Manat",
    "TND": "Tunisian Dinar",
    "TOP": "Tongan Paʻanga",
    "TRY": "Turkish Lira",
    "TTD": "Trinidad & Tobago Dollar",
    "TWD": "New Taiwan Dollar",
    "TZS": "Tanzanian Shilling",
    "UAH": "Ukrainian Hryvnia",
    "UGX": "Ugandan Shilling",
    "USD": "US Dollar",
    "UYU": "Uruguayan Peso",
    "UZS": "Uzbekistani Som",
    "VES": "Venezuelan Bolívar",
    "VND": "Vietnamese Dong",
    "VUV": "Vanuatu Vatu",
    "WST": "Samoan Tala",
    "XAF": "Central African CFA Franc",
    "XCD": "East Caribbean Dollar",
    "XOF": "West African CFA Franc",
    "XPF": "CFP Franc",
    "YER": "Yemeni Rial",
    "ZAR": "South African Rand",
    "ZMW": "Zambian Kwacha",
    "ZWL": "Zimbabwean Dollar",
}

#: Spellings that are neither the canonical name nor a code, but that a real
#: export or a real person writes. SHORT on purpose: a bare "Dollar",
#: "Peso", "Krone" or "Rupee" is NOT here, because each names several real
#: currencies and picking one would misprice a deal.
ALIASES: dict[str, str] = {
    "us dollars": "USD",
    "usd dollar": "USD",
    "united states dollar": "USD",
    "american dollar": "USD",
    "u s dollar": "USD",
    "pound sterling": "GBP",
    "sterling": "GBP",
    "uk pound": "GBP",
    "pound": "GBP",
    "euros": "EUR",
    "indian rupees": "INR",
    "rs": "INR",
    "inr rupee": "INR",
    "dirham": "AED",
    "uae dirhams": "AED",
    "saudi riyal": "SAR",
    "riyal": "SAR",
    "singapore dollars": "SGD",
    "australian dollars": "AUD",
    "canadian dollars": "CAD",
    "japanese yen": "JPY",
    "yen": "JPY",
    "swiss francs": "CHF",
    "chinese yuan": "CNY",
    "renminbi": "CNY",
    "yuan": "CNY",
    "south african rand": "ZAR",
    "rand": "ZAR",
    "malaysian ringgit": "MYR",
    "ringgit": "MYR",
    "philippine pesos": "PHP",
    "thai baht": "THB",
    "baht": "THB",
    "korean won": "KRW",
    "won": "KRW",
    "new taiwan dollar": "TWD",
    "israeli shekel": "ILS",
    "shekel": "ILS",
    "vietnamese dong": "VND",
    "dong": "VND",
    "indonesian rupiah": "IDR",
    "rupiah": "IDR",
}

_PUNCT = re.compile(r"[^a-z0-9]+")
_SPACE = re.compile(r"\s+")


def _key(raw: str) -> str:
    return _SPACE.sub(" ", _PUNCT.sub(" ", raw.strip().lower())).strip()


class UnknownCurrency(ValueError):
    """A currency value this vocabulary cannot turn into a code.

    Its own type so callers can phrase the refusal for their own surface
    without string-matching a message.
    """


#: Keyed through `_key`, NOT `name.lower()`. "Bosnia-Herzegovina Convertible
#: Mark" normalises its hyphen to a space, so a raw-lowered key could never be
#: hit — the name was on the list and still refused.
_BY_NAME = {_key(name): code for code, name in ISO_4217.items()}

def canonical_currency(raw: str | None) -> str | None:
    """A currency as its ISO 4217 CODE, or None when nothing was stated.

    Accepts a code ("USD", "usd") or a name ("US Dollar", "us dollars").
    Raises `UnknownCurrency` for a value it cannot resolve -- a unit that
    cannot be read must not become three truncated characters, and must not be
    dropped while its amount survives.
    """
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    key = _key(txt)
    if len(key) == 3 and key.upper() in ISO_4217:
        return key.upper()
    hit = _BY_NAME.get(key) or ALIASES.get(key)
    if hit is not None:
        return hit
    raise UnknownCurrency(
        f"Currency {txt!r} is not a currency we recognise. Use the 3-letter "
        f"code (e.g. USD, INR, GBP) or the full name (e.g. US Dollar)."
    )


def currency_names() -> list[str]:
    """Every canonical name, alphabetical."""
    return sorted(ISO_4217.values())
