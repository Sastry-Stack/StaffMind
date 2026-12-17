
from src.services.name_search import normalize_name_term, person_name_predicate


class TestNormalizeNameTerm:
    def test_lowercases(self):
        assert normalize_name_term("Mark Marsh") == "mark marsh"

    def test_collapses_internal_whitespace(self):
        assert normalize_name_term("Mark   Marsh") == "mark marsh"

    def test_trims(self):
        assert normalize_name_term("  Mark Marsh  ") == "mark marsh"

    def test_treats_a_comma_as_a_separator(self):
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
        assert normalize_name_term("Marsh") == "marsh"


class TestPredicateGuard:
    def test_empty_term_yields_no_predicate(self):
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
