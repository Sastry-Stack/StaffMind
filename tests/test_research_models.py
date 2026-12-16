def test_research_tables_carry_the_tenant_key_and_the_cascade_policy():
    from src.models.research import ResearchSubject, ResearchRun, ResearchFact, ResearchCost
    assert "org_id" in ResearchSubject.__table__.c
    assert ResearchSubject.__table__.c.contact_id.foreign_keys.pop().ondelete == "CASCADE"
    assert ResearchRun.__table__.c.subject_id.foreign_keys.pop().ondelete == "SET NULL"
    assert ResearchFact.__table__.c.subject_id.foreign_keys.pop().ondelete == "CASCADE"
    assert ResearchCost.__table__.c.run_id.foreign_keys.pop().ondelete == "CASCADE"


def test_every_research_table_is_tenant_scoped_and_exported():
    import src.models as models
    from src.models import research

    names = [
        "ResearchSubject", "ResearchRun", "ResearchCost", "ResearchFact",
        "ResearchItem", "ResearchCompetitor", "ResearchView",
    ]
    for n in names:
        cls = getattr(research, n)
        assert getattr(models, n) is cls
        assert not cls.__table__.c.org_id.nullable


def test_research_unique_and_partial_indexes_are_declared():
    from src.models.research import ResearchSubject, ResearchView

    subj = {i.name: i for i in ResearchSubject.__table__.indexes}
    for name in ("uq_research_subjects_account", "uq_research_subjects_contact",
                 "uq_research_subjects_lead_kind"):
        assert subj[name].unique
        assert subj[name].dialect_options["postgresql"]["where"] is not None
    view = {i.name: i for i in ResearchView.__table__.indexes}
    assert view["uq_research_views_feed"].unique


def test_a_fact_and_a_competitor_citation_say_what_their_date_means():
    # Owner decision 2026-11-05: an undated page's fact carries the read date.
    from src.models.research import ResearchCompetitor, ResearchFact

    for table in (ResearchFact.__table__, ResearchCompetitor.__table__):
        col = table.c.date_basis
        assert not col.nullable
        assert col.server_default.arg == "published"
