"""Pure tests for the one person-name match rule (`services/name_search`).

The SQL arms are exercised against real Postgres in
`tests/integration/test_name_search_live.py` — the tombstone for the 2026-12-09
prod report ("Mark Marsh" → 0 results). What is testable purely is the TERM
normalization, which is where the "Last, First" and whitespace handling live.
"""

from src.services.name_search import normalize_name_term, person_name_predicate


class TestNormalizeNameTerm:
    def test_lowercases(self):
        assert normalize_name_term("Mark Marsh") == "mark marsh"

    def test_collapses_internal_whitespace(self):
        assert normalize_name_term("Mark   Marsh") == "mark marsh"

    def test_trims(self):
        assert normalize_name_term("  Mark Marsh  ") == "mark marsh"

    def test_treats_a_comma_as_a_separator(self):
        """"Marsh, Mark" is what an Outlook / D365 export hands you."""
        assert normalize_name_term("Marsh, Mark") == "marsh mark"

    def test_comma_with_no_space_still_separates(self):
        assert normalize_name_term("Marsh,Mark") == "marsh mark"

    def test_tabs_and_newlines_are_whitespace(self):
        assert normalize_name_term("Mark\t\nMarsh") == "mark marsh"

    def test_empty_and_none_normalize_to_empty(self):
        assert normalize_name_term("") == ""
        assert normalize_name_term(None) == ""
        assert normalize_name_term("   ") == ""

    def test_a_single_token_is_left_alone(self):
        """The pre-existing single-name search must not change behaviour."""
        assert normalize_name_term("Marsh") == "marsh"


class TestPredicateGuard:
    def test_empty_term_yields_no_predicate(self):
        """So a caller can skip it rather than AND-ing in a match-everything."""
        from src.models.contact import Contact

        assert person_name_predicate(
            Contact.first_name, Contact.last_name, ""
        ) is None
        assert person_name_predicate(
            Contact.first_name, Contact.last_name, None
        ) is None
        assert person_name_predicate(
            Contact.first_name, Contact.last_name, "   "
        ) is None

    def test_a_real_term_yields_a_predicate(self):
        from src.models.contact import Contact

        assert person_name_predicate(
            Contact.first_name, Contact.last_name, "Mark Marsh"
        ) is not None
