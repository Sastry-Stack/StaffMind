
from __future__ import annotations

from src.agents.base import _escape_stray_quotes, extract_json_object

_RCM_REPLY = """{
  "facts": [
    {
      "field": "what_they_do",
      "value_json": "Surgical billing services",
      "quote": "Acme Health, a leading healthcare revenue cycle management ("RCM") company serving the surgical market, has acquired MedTek, LLC.",
      "url": "https://example.com/news"
    }
  ],
  "items": []
}"""


def test_the_medtek_reply_is_read_with_its_quote_marks_kept() -> None:
    out = extract_json_object(_RCM_REPLY)
    fact = out["facts"][0]
    assert fact["field"] == "what_they_do"
    assert '("RCM")' in fact["quote"]
    assert out["items"] == []


def test_the_same_reply_inside_a_code_fence_is_read() -> None:
    out = extract_json_object("Here you go:\n```json\n" + _RCM_REPLY + "\n```")
    assert '("RCM")' in out["facts"][0]["quote"]


def test_a_well_formed_reply_is_left_exactly_as_it_was() -> None:
    good = '{"quote": "He said \\"hello\\" and left", "n": 1, "tags": ["a", "b"]}'
    assert _escape_stray_quotes(good) == good
    assert extract_json_object(good)["quote"] == 'He said "hello" and left'


def test_quotes_mid_sentence_are_escaped_but_real_closing_quotes_are_not() -> None:
    raw = '{"a": "the "best" offer", "b": ["x", "y"], "c": {"d": "e"}}'
    out = extract_json_object(raw)
    assert out == {"a": 'the "best" offer', "b": ["x", "y"], "c": {"d": "e"}}


def test_what_cannot_be_repaired_is_still_an_empty_answer() -> None:
    assert extract_json_object('{"facts": [{"field": "industry", "value_json": "IT') == {}
    assert extract_json_object("no json here at all") == {}
