"""Unit tests for HTML, JSON, multi-locale price parsing, and diff helpers."""

from __future__ import annotations

from decimal import Decimal

import pytest

from pulsewatch.domain.exceptions import ExtractionError
from pulsewatch.domain.parsers import (
    build_unified_diff,
    compute_content_hash,
    extract_content,
    extract_from_html,
    extract_from_json,
    parse_price,
)


class TestHtmlExtraction:
    def test_extract_with_css_selector_normalizes_whitespace(self) -> None:
        html = """
        <html>
          <body>
            <div class="price">  ₺1.299,90   TL </div>
            <div class="price">  Kampanya   Aktif </div>
          </body>
        </html>
        """
        result = extract_from_html(html, selector=".price")
        assert result == "₺1.299,90 TL\nKampanya Aktif"

    def test_extract_without_selector_strips_scripts_and_styles(self) -> None:
        html = """
        <html>
          <head><style>.a { color: red; }</style></head>
          <body>
            <script>console.log("hidden")</script>
            <h1>Status</h1>
            <p>All systems operational.</p>
          </body>
        </html>
        """
        result = extract_from_html(html)
        assert "hidden" not in result
        assert "color: red" not in result
        assert "Status" in result
        assert "All systems operational." in result

    def test_extract_raises_when_selector_has_no_match(self) -> None:
        with pytest.raises(ExtractionError, match="matched no elements"):
            extract_from_html("<div>Hello</div>", selector=".nonexistent")

    def test_extract_raises_when_matched_element_is_empty(self) -> None:
        with pytest.raises(ExtractionError, match="only empty text"):
            extract_from_html("<div class='empty'>   </div>", selector=".empty")

    def test_extract_raises_on_invalid_selector(self) -> None:
        with pytest.raises(ExtractionError, match="Invalid CSS selector"):
            extract_from_html("<div>Hello</div>", selector="div[[[bad")


class TestJsonExtraction:
    def test_extract_nested_dot_and_bracket_paths(self) -> None:
        payload = '{"data": {"items": [{"price": 49.99}, {"price": 79.50}]}}'
        assert extract_from_json(payload, "data.items[0].price") == "49.99"
        assert extract_from_json(payload, "data.items.1.price") == "79.5"

    def test_extract_returns_canonical_json_for_objects(self) -> None:
        payload = '{"meta": {"b": 2, "a": 1}}'
        assert extract_from_json(payload, "meta") == '{"a": 1, "b": 2}'

    def test_extract_raises_on_invalid_json(self) -> None:
        with pytest.raises(ExtractionError, match="not valid JSON"):
            extract_from_json("{invalid", "a")

    def test_extract_raises_on_missing_key_or_index_out_of_bounds(self) -> None:
        payload = '{"items": [10]}'
        with pytest.raises(ExtractionError, match="missing key"):
            extract_from_json(payload, "missing")
        with pytest.raises(ExtractionError, match="out of bounds"):
            extract_from_json(payload, "items[5]")

    def test_extract_raises_on_null_or_empty_path(self) -> None:
        with pytest.raises(ExtractionError, match="resolved to null"):
            extract_from_json('{"price": null}', "price")
        with pytest.raises(ExtractionError, match="must not be empty"):
            extract_from_json('{"price": 10}', "   ")

    def test_extract_content_dispatches_to_json_or_html(self) -> None:
        assert extract_content('{"k": "v"}', json_path="k") == "v"
        assert extract_content("<p>Hi</p>", selector="p") == "Hi"


class TestPriceParsing:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("$1,299.99", Decimal("1299.99")),
            ("₺1.299,90", Decimal("1299.90")),
            ("1.299,90 TL", Decimal("1299.90")),
            ("€ 2 300,50", Decimal("2300.50")),
            ("49.95 USD", Decimal("49.95")),
            ("12,50 €", Decimal("12.50")),
            ("0,99", Decimal("0.99")),
            ("1,200", Decimal("1200")),
            ("1,250,000", Decimal("1250000")),
            ("1.250.000", Decimal("1250000")),
            ("0", Decimal("0")),
            ("Price: 420", Decimal("420")),
        ],
    )
    def test_parse_valid_multi_locale_prices(self, raw: str, expected: Decimal) -> None:
        assert parse_price(raw) == expected

    @pytest.mark.parametrize("raw", ["Out of stock", "", "   ", "-19.99 USD"])
    def test_parse_invalid_prices_raises(self, raw: str) -> None:
        with pytest.raises(ExtractionError):
            parse_price(raw)


class TestHashingAndDiffing:
    def test_content_hash_is_deterministic_sha256(self) -> None:
        digest = compute_content_hash("hello pulsewatch")
        assert len(digest) == 64
        assert digest == compute_content_hash("hello pulsewatch")
        assert digest != compute_content_hash("hello pulsewatch!")

    def test_unified_diff_shows_changes_and_truncates_large_diffs(self) -> None:
        diff = build_unified_diff("line1\nold", "line1\nnew")
        assert "-old" in diff
        assert "+new" in diff

        large_prev = "\n".join(f"old-{i}" for i in range(60))
        large_curr = "\n".join(f"new-{i}" for i in range(60))
        truncated = build_unified_diff(large_prev, large_curr, max_lines=10)
        assert "more lines truncated" in truncated
