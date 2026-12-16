"""Pure email rules — channel resolution, sink detection, message building.

These hold the guarantees that make outbound email honest:

  * a local mail catcher is RECOGNISED, so nothing can report it as delivery;
  * per-org config beats deployment env (email identity belongs to a tenant);
  * a proposal carries Reply-To, an HTML alternative and its attachment;
  * the approved words are reproduced verbatim — the summary is added around
    them, never in place of them.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.services.email_rules import (
    Attachment,
    build_message,
    is_dev_sink,
    proposal_bodies,
    resolve_channel,
)


class TestSinkDetection:
    @pytest.mark.parametrize("host", [
        "mailpit", "MailPit", "mailhog", "localhost", "127.0.0.1",
        "host.docker.internal", "smtp4dev", "mail.local", "relay.localhost",
    ])
    def test_local_catchers_are_sinks(self, host):
        assert is_dev_sink(host) is True

    @pytest.mark.parametrize("host", [
        "smtp.office365.com", "email-smtp.us-east-1.amazonaws.com",
        "smtp.sendgrid.net", "smtp.pinacca.com", "", None,
    ])
    def test_real_relays_are_not_sinks(self, host):
        assert is_dev_sink(host) is False


class TestChannelResolution:
    ENV = dict(env_host="smtp.sendgrid.net", env_port=587,
               env_from="no-reply@pinacca.com", env_username="apikey",
               env_password="secret")

    def test_env_is_the_fallback(self):
        ch = resolve_channel(org_cfg=None, **self.ENV)
        assert ch.source == "env"
        assert ch.host == "smtp.sendgrid.net"
        assert ch.from_address == "no-reply@pinacca.com"
        assert ch.configured is True
        assert ch.is_sink is False

    def test_org_config_wins_over_env(self):
        ch = resolve_channel(
            org_cfg={
                "from_address": "sales@customer.example",
                "smtp_host": "smtp.office365.com", "smtp_port": 587,
                "smtp_username": "svc@customer.example",
                "smtp_password_encrypted": "enc::pw",
                "smtp_use_starttls": True,
            },
            decrypt=lambda blob: blob.replace("enc::", ""),
            **self.ENV,
        )
        assert ch.source == "org"
        assert ch.host == "smtp.office365.com"
        assert ch.from_address == "sales@customer.example"
        assert ch.password == "pw"

    def test_undecryptable_password_never_becomes_an_unauthenticated_send(self):
        """Silently dropping the password would send unauthenticated mail as
        the org's address — the server must refuse us instead."""
        def boom(_blob):
            raise ValueError("bad key")

        ch = resolve_channel(
            org_cfg={"from_address": "a@b.example", "smtp_host": "smtp.b.example",
                     "smtp_password_encrypted": "enc::x"},
            decrypt=boom, **self.ENV,
        )
        assert ch.password is None

    def test_missing_from_address_is_not_configured(self):
        ch = resolve_channel(org_cfg=None, env_host="smtp.x.example",
                             env_port=25, env_from="")
        assert ch.configured is False

    def test_sink_flag_follows_the_resolved_host(self):
        assert resolve_channel(org_cfg=None, env_host="mailpit", env_port=1025,
                              env_from="a@b.example").is_sink is True
        org = resolve_channel(
            org_cfg={"from_address": "a@b.example", "smtp_host": "mailhog"},
            env_host="smtp.real.example", env_port=587, env_from="c@d.example")
        assert org.is_sink is True


class TestMessageBuilding:
    CH = resolve_channel(org_cfg=None, env_host="smtp.real.example",
                         env_port=587, env_from="no-reply@pinacca.com")

    def test_reply_to_is_set_so_a_reply_reaches_a_human(self):
        msg = build_message(
            channel=self.CH, to_address="cust@acme.example",
            subject="Proposal", text_body="Hello",
            reply_to="rep@pinacca.com", reply_to_name="Kannan Virdhagiri",
        )
        assert "rep@pinacca.com" in msg["Reply-To"]
        assert "Kannan Virdhagiri" in msg["Reply-To"]

    def test_message_id_is_always_present(self):
        msg = build_message(channel=self.CH, to_address="a@b.example",
                            subject="s", text_body="t")
        assert msg["Message-ID"]
        assert "@" in msg["Message-ID"]

    def test_html_alternative_and_attachment_both_survive(self):
        pdf = b"%PDF-1.4 fake"
        msg = build_message(
            channel=self.CH, to_address="a@b.example", subject="s",
            text_body="plain", html_body="<p>rich</p>",
            attachments=[Attachment(filename="Proposal-OPP-1-v1.pdf", content=pdf)],
        )
        types = {part.get_content_type() for part in msg.walk()}
        assert "text/plain" in types
        assert "text/html" in types
        assert "application/pdf" in types
        names = [p.get_filename() for p in msg.walk() if p.get_filename()]
        assert names == ["Proposal-OPP-1-v1.pdf"]
        attached = [p for p in msg.walk() if p.get_content_type() == "application/pdf"]
        assert attached[0].get_payload(decode=True) == pdf

    def test_from_name_is_the_human_when_given(self):
        msg = build_message(channel=self.CH, to_address="a@b.example",
                            subject="s", text_body="t", from_name="Hema Attibele")
        assert "Hema Attibele" in msg["From"]
        assert "no-reply@pinacca.com" in msg["From"]


class TestProposalBodies:
    def test_approved_words_are_reproduced_verbatim(self):
        approved = "Thanks for your time on Tuesday.\n\nHere is our proposal."
        b = proposal_bodies(
            body_markdown=approved, account_name="Life is Good",
            quote_number="OPP-1234", quote_version=2,
            amount=Decimal("265870.00"), currency="USD",
            validity_until=date(2026, 9, 30), sender_name="Hema Attibele",
            attachment_name="Proposal-OPP-1234-v2.pdf",
        )
        # A reviewer approved these sentences; nothing may rewrite them.
        assert "Thanks for your time on Tuesday." in b.text
        assert "Here is our proposal." in b.text
        assert "Thanks for your time on Tuesday." in b.html

    def test_summary_states_the_quote_facts(self):
        b = proposal_bodies(
            body_markdown="Body.", account_name="Life is Good",
            quote_number="OPP-1234", quote_version=2,
            amount=Decimal("265870.00"), currency="USD",
            validity_until=date(2026, 9, 30), sender_name=None,
            attachment_name="p.pdf",
        )
        for expected in ("OPP-1234", "v2", "Life is Good", "USD 265,870.00",
                         # The proposal's date convention, shared with the PDF
                         # so the message and the file it carries never print
                         # the same date two different ways. ISO signs nothing.
                         "September 30, 2026", "p.pdf"):
            assert expected in b.text, expected
            assert expected in b.html, expected
        assert "2026-09-30" not in b.html

    def test_absent_facts_are_omitted_not_invented(self):
        b = proposal_bodies(
            body_markdown="Body.", account_name="Acme",
            quote_number="OPP-9", quote_version=1, amount=None, currency="USD",
            validity_until=None, sender_name=None, attachment_name=None,
        )
        assert "Valid until" not in b.text
        assert "Attached" not in b.text
        assert "—" in b.text  # value unknown renders as an em-dash, not 0.00

    def test_html_escapes_customer_supplied_text(self):
        b = proposal_bodies(
            body_markdown="5 < 6 & <script>alert(1)</script>",
            account_name="A & B <Ltd>", quote_number="OPP-1", quote_version=1,
            amount=1, currency="USD", validity_until=None,
            sender_name=None, attachment_name=None,
        )
        assert "<script>" not in b.html
        assert "&lt;script&gt;" in b.html
        assert "A &amp; B &lt;Ltd&gt;" in b.html


class TestEmailTestMode:
    """The mandatory guardrail. This database holds REAL customer contacts, so
    these are the tests that stop a dev run from emailing an actual customer."""

    APPROVED = ["skoonisetty@pinacca.com", "nnarasimhaiah@pinacca.com"]

    def test_delivers_to_every_approved_mailbox_and_nobody_else(self):
        from src.services.email_rules import apply_test_mode

        r = apply_test_mode(
            to_address="richard.walker@ziply.com",
            subject="Proposal — TIBCO migration",
            test_mode=True, test_recipients=self.APPROVED,
        )
        assert r.active is True
        assert r.to_addresses == self.APPROVED
        assert "richard.walker@ziply.com" not in r.to_addresses
        assert r.intended_to == "richard.walker@ziply.com"
        assert "was NOT emailed" in r.note

    def test_subject_carries_the_local_test_prefix(self):
        from src.services.email_rules import LOCAL_TEST_PREFIX, apply_test_mode

        r = apply_test_mode(to_address="a@customer.example", subject="Quarterly review",
                            test_mode=True, test_recipients=self.APPROVED)
        assert r.subject.startswith(LOCAL_TEST_PREFIX)
        assert r.subject == "[LOCAL TEST] Quarterly review"

    def test_empty_recipient_list_REFUSES_rather_than_falling_back(self):
        """The one that matters most: a misconfigured safe-mode must not
        silently deliver to the real customer."""
        from src.services.email_rules import TestModeMisconfigured, apply_test_mode

        for empty in (None, [], ["", "  "]):
            with pytest.raises(TestModeMisconfigured):
                apply_test_mode(to_address="real@customer.example", subject="s",
                                test_mode=True, test_recipients=empty)

    def test_disabling_test_mode_restores_the_real_recipient(self):
        """Production behaviour, reached by configuration alone — no code change."""
        from src.services.email_rules import apply_test_mode

        r = apply_test_mode(to_address="real@customer.example", subject="Proposal",
                            test_mode=False, test_recipients=self.APPROVED)
        assert r.active is False
        assert r.to_addresses == ["real@customer.example"]
        assert r.subject == "Proposal"      # no prefix in production
        assert r.note == ""

    def test_banner_names_the_intended_recipient_in_the_body(self):
        from src.services.email_rules import apply_test_mode, test_mode_banner

        r = apply_test_mode(to_address="richard.walker@ziply.com", subject="s",
                            test_mode=True, test_recipients=self.APPROVED)
        text, html = test_mode_banner(r)
        assert "LOCAL TEST" in text and "LOCAL TEST" in html
        assert "richard.walker@ziply.com" in text
        assert "richard.walker@ziply.com" in html

    def test_no_banner_when_test_mode_is_off(self):
        from src.services.email_rules import apply_test_mode, test_mode_banner

        r = apply_test_mode(to_address="a@b.example", subject="s",
                            test_mode=False, test_recipients=self.APPROVED)
        assert test_mode_banner(r) == ("", "")

    def test_a_built_message_never_carries_cc_or_bcc(self):
        """No copy list exists to leak a customer address through."""
        ch = resolve_channel(org_cfg=None, env_host="smtp.real.example",
                             env_port=587, env_from="no-reply@pinacca.com")
        msg = build_message(
            channel=ch, to_address=self.APPROVED, subject="[LOCAL TEST] s",
            text_body="t", html_body="<p>t</p>",
        )
        assert msg["Cc"] is None
        assert msg["Bcc"] is None
        # Both approved mailboxes are addressed on the one message.
        for addr in self.APPROVED:
            assert addr in msg["To"]


class TestGraphChannelSelection:
    """Graph sends AS the salesperson (their Sent Items, replies to them).
    Choosing it wrongly is worse than not having it, so the conditions are
    pinned here."""

    ENV = dict(env_host="smtp.sendgrid.net", env_port=587,
               env_from="no-reply@pinacca.com")

    def test_graph_is_used_when_enabled_credentialed_and_we_know_the_mailbox(self):
        ch = resolve_channel(org_cfg=None, graph_enabled=True,
                             graph_configured=True,
                             send_as="mlakkamram@pinacca.com", **self.ENV)
        assert ch.kind == "graph"
        assert ch.send_as == "mlakkamram@pinacca.com"
        assert ch.from_address == "mlakkamram@pinacca.com"
        assert ch.is_sink is False
        assert ch.configured is True

    def test_credentials_alone_do_not_switch_email_to_graph(self):
        """GRAPH_* already exist for Teams. A tenant consented to Teams scopes
        has NOT necessarily granted Mail.Send — flipping on credentials alone
        would 403 every customer send."""
        ch = resolve_channel(org_cfg=None, graph_enabled=False,
                             graph_configured=True,
                             send_as="rep@pinacca.com", **self.ENV)
        assert ch.kind == "smtp"

    def test_enabled_but_unconfigured_falls_back_to_smtp(self):
        ch = resolve_channel(org_cfg=None, graph_enabled=True,
                             graph_configured=False,
                             send_as="rep@pinacca.com", **self.ENV)
        assert ch.kind == "smtp"

    def test_no_mailbox_to_send_as_falls_back_to_smtp(self):
        """System mail (digests, resets) has no owning salesperson — it must
        still go, from the relay identity."""
        for empty in (None, "", "   "):
            ch = resolve_channel(org_cfg=None, graph_enabled=True,
                                 graph_configured=True, send_as=empty, **self.ENV)
            assert ch.kind == "smtp"

    def test_graph_beats_a_configured_org_relay(self):
        """When both are available the salesperson's own mailbox wins — that is
        the entire point of the Graph work."""
        ch = resolve_channel(
            org_cfg={"from_address": "sales@org.example", "smtp_host": "smtp.org.example"},
            graph_enabled=True, graph_configured=True,
            send_as="rep@pinacca.com", **self.ENV)
        assert ch.kind == "graph"
