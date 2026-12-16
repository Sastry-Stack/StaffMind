"""The shared email shell — the rules that keep it readable in Outlook.

Outlook (Windows) renders with the Word engine. These assert the constraints
that survive it, so a future "tidy-up" that swaps tables for divs fails here
rather than in a customer's inbox.
"""

from __future__ import annotations

from src.notifications.templates import password_reset
from src.services.email_rules import inject_banner_html

URL = "http://localhost:8701/reset-password?token=abc123"


def test_reset_mail_is_branded_html_with_a_working_fallback():
    subject, html, text = password_reset(recipient_name="Administrator", reset_url=URL)

    assert subject == "Reset your StaffMind password"
    assert "Hello Administrator," in html
    assert "Reset Password" in html
    # The URL appears as copyable text too: gateways and Outlook's protected
    # view disable buttons, and a reset whose only affordance is dead is a
    # support ticket.
    assert html.count(URL) >= 2
    # Plain-text alternative carries the same link for HTML-refusing clients.
    assert URL in text and "StaffMind" in text


def test_layout_survives_the_word_engine():
    _, html, _ = password_reset(recipient_name="A", reset_url=URL)

    assert html.startswith("<!DOCTYPE html>")
    assert "<table" in html                      # tables, not flex/grid
    assert "display:flex" not in html
    assert "display:grid" not in html
    # Layout must be inline: Gmail strips <head> styles on forward.
    assert "<style" not in html.lower()


def test_the_brand_mark_is_never_an_attachment():
    """ACS 1.1.0 has no contentId, so a `cid:` image arrives as a visible
    ATTACHMENT beside a broken-image box. Whatever else changes, that route
    stays shut and the caller is never handed a file to attach."""
    from src.notifications.templates import inline_images

    _, html, _ = password_reset(recipient_name="A", reset_url=URL)
    assert "cid:" not in html
    assert inline_images() == []


def test_the_mark_is_a_letterform_not_an_image():
    """Logos were removed: the mark is a drawn letter in a coloured badge."""
    _, html, _ = password_reset(recipient_name="A", reset_url=URL)
    assert "<img" not in html
    assert "border-radius:8px" in html


def test_the_button_has_room_around_it():
    """Outlook ignores margin on tables; spacing must come from spacer rows,
    and the button's padding must sit on the <td>, not the inline <a>."""
    _, html, _ = password_reset(recipient_name="A", reset_url=URL)
    # Count the SPACER ROWS specifically: a bare "line-height:28px" also
    # appears on the footer's icon tile, and a global count silently couples
    # this test to unrelated chrome.
    assert html.count("height:28px;line-height:28px;font-size:0") == 2
    assert "padding:14px 32px" in html                   # padding on the cell


def test_recipient_name_is_escaped():
    _, html, _ = password_reset(recipient_name='<script>alert(1)</script>', reset_url=URL)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_test_mode_banner_lands_inside_the_document():
    """Prepending put markup before <!DOCTYPE> — Outlook rendered it as stray
    text above a broken layout."""
    _, html, _ = password_reset(recipient_name="A", reset_url=URL)
    banner = '<div id="tm">redirected</div>'

    out = inject_banner_html(html, banner)

    assert out.startswith("<!DOCTYPE html>")
    assert banner in out
    assert out.index("<body") < out.index(banner)      # inside the body
    assert out.index(banner) < out.index("Hello A,")   # above the content


def test_banner_injection_tolerates_a_bare_fragment():
    assert inject_banner_html("<p>hi</p>", "<b>!</b>") == "<b>!</b><p>hi</p>"
    assert inject_banner_html("<p>hi</p>", "") == "<p>hi</p>"
