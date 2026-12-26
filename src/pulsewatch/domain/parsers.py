"""Pure extraction, normalization, diffing, and multi-locale price parsing utilities."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

from bs4 import BeautifulSoup

from pulsewatch.domain.exceptions import ExtractionError

_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_PRICE_TOKEN_RE = re.compile(r"(?<!\d)(-?\d[\d.,\s\u00a0]*\d|-?\d)(?!\d)")
_BRACKET_INDEX_RE = re.compile(r"^([^\[\]]+)\[(\d+)\]$")


def _normalize_text(text: str, *, ignore_whitespace: bool) -> str:
    if not ignore_whitespace:
        return text.strip()
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def extract_from_html(
    html: str,
    selector: str | None = None,
    *,
    ignore_whitespace: bool = True,
) -> str:
    """Extract normalized text from HTML, optionally constrained by a CSS selector."""
    soup = BeautifulSoup(html, "html.parser")

    if selector is not None:
        try:
            matches = soup.select(selector)
        except Exception as exc:
            raise ExtractionError(f"Invalid CSS selector '{selector}': {exc}") from exc

        if not matches:
            raise ExtractionError(f"CSS selector '{selector}' matched no elements.")

        fragments = [
            _normalize_text(el.get_text(separator=" "), ignore_whitespace=ignore_whitespace)
            for el in matches
        ]
        extracted = "\n".join(fragment for fragment in fragments if fragment)
        if not extracted:
            raise ExtractionError(f"CSS selector '{selector}' matched only empty text.")
        return extracted

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    text = _normalize_text(soup.get_text(separator="\n"), ignore_whitespace=ignore_whitespace)
    if not text:
        raise ExtractionError("HTML document contained no extractable text.")
    return text


def extract_from_json(payload: str, json_path: str) -> str:
    """Extract a value from a JSON string using dot/bracket path notation.

    Supports paths like ``data.pricing.amount``, ``items.0.price``, or ``items[0].price``.
    """
    try:
        current: object = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Response is not valid JSON: {exc.msg}") from exc

    if not json_path.strip():
        raise ExtractionError("JSON path must not be empty.")

    for segment in json_path.split("."):
        bracket_match = _BRACKET_INDEX_RE.match(segment)
        if bracket_match is not None:
            key, index_str = bracket_match.group(1), bracket_match.group(2)
            current = _step_dict(current, key, json_path)
            current = _step_list(current, int(index_str), json_path)
        elif isinstance(current, list) and segment.isdigit():
            current = _step_list(current, int(segment), json_path)
        else:
            current = _step_dict(current, segment, json_path)

    if current is None:
        raise ExtractionError(f"JSON path '{json_path}' resolved to null.")
    if isinstance(current, (dict, list)):
        return json.dumps(current, sort_keys=True, ensure_ascii=False)
    return str(current)


def _step_dict(node: object, key: str, full_path: str) -> object:
    if not isinstance(node, dict):
        raise ExtractionError(
            f"JSON path '{full_path}' expected object for key '{key}', got {type(node).__name__}."
        )
    if key not in node:
        raise ExtractionError(f"JSON path '{full_path}' missing key '{key}'.")
    return node[key]


def _step_list(node: object, index: int, full_path: str) -> object:
    if not isinstance(node, list):
        raise ExtractionError(
            f"JSON path '{full_path}' expected array for index {index}, got {type(node).__name__}."
        )
    if index < 0 or index >= len(node):
        raise ExtractionError(
            f"JSON path '{full_path}' index {index} out of bounds (len={len(node)})."
        )
    return node[index]


def extract_content(
    body: str,
    *,
    selector: str | None = None,
    json_path: str | None = None,
    ignore_whitespace: bool = True,
) -> str:
    """Extract target content using JSON path if configured, otherwise HTML parsing."""
    if json_path is not None:
        return extract_from_json(body, json_path)
    return extract_from_html(body, selector=selector, ignore_whitespace=ignore_whitespace)


def parse_price(raw_text: str) -> Decimal:
    """Parse a positive numeric price from multi-locale currency text.

    Handles formats such as ``$1,299.99``, ``₺1.299,90``, ``€ 2 300,50``,
    ``49.95 USD``, ``1,200``, and ``12,50``.
    """
    match = _PRICE_TOKEN_RE.search(raw_text)
    if match is None:
        raise ExtractionError(f"No numeric price found in value: {raw_text!r}")

    token = match.group(1).replace(" ", "").replace("\u00a0", "")
    if token.startswith("-"):
        raise ExtractionError(f"Negative price is not valid: {raw_text!r}")

    normalized = _normalize_numeric_separators(token)
    try:
        value = Decimal(normalized)
    except InvalidOperation as exc:
        raise ExtractionError(f"Could not parse price from {raw_text!r}") from exc

    if not value.is_finite() or value < 0:
        raise ExtractionError(f"Invalid parsed price value from {raw_text!r}")
    return value


def _normalize_numeric_separators(token: str) -> str:
    has_dot = "." in token
    has_comma = "," in token

    if has_dot and has_comma:
        # Rightmost separator is the decimal mark; the other marks thousands.
        if token.rfind(",") > token.rfind("."):
            return token.replace(".", "").replace(",", ".")
        return token.replace(",", "")

    if has_comma:
        parts = token.split(",")
        if len(parts) > 2:
            # Multiple commas (e.g., 1,250,000) -> thousands separators.
            return "".join(parts)
        integer_part, frac_part = parts
        if len(frac_part) == 3 and 1 <= len(integer_part) <= 3 and integer_part != "0":
            # Single comma followed by exactly 3 digits (e.g., 1,200) -> thousands separator.
            return integer_part + frac_part
        return f"{integer_part}.{frac_part}"

    if has_dot:
        parts = token.split(".")
        if len(parts) > 2:
            # Multiple dots (e.g., 1.250.000) -> European thousands separators.
            return "".join(parts)
        return token

    return token


def compute_content_hash(content: str) -> str:
    """Compute a deterministic SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def build_unified_diff(previous: str, current: str, *, max_lines: int = 40) -> str:
    """Create a concise unified diff between two text snapshots."""
    diff_lines = list(
        difflib.unified_diff(
            previous.splitlines(),
            current.splitlines(),
            fromfile="previous",
            tofile="current",
            lineterm="",
            n=2,
        )
    )
    if len(diff_lines) > max_lines:
        truncated = diff_lines[:max_lines]
        truncated.append(f"... ({len(diff_lines) - max_lines} more lines truncated)")
        return "\n".join(truncated)
    return "\n".join(diff_lines)
