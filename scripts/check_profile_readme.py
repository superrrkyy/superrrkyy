#!/usr/bin/env python3
"""Quality checks for the Profile README and its local references.

Run with ``python3 scripts/check_profile_readme.py``. Set
``CHECK_EXTERNAL_LINKS=1`` to probe external hyperlinks (used by CI).
"""
from __future__ import annotations

import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
REQUIRED_SECTIONS = [
    "Tentang Saya",
    "Tech Stack",
    "Proyek Unggulan",
    "Website Live",
    "Mari Terhubung",
]
class ReadmeParser(HTMLParser):
    """Collect links, IDs, and the tag counts relevant to this README."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.hrefs: set[str] = set()
        self.external_link_targets: set[str] = set()
        self.tag_counts: Counter[str] = Counter()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_tag(tag, attrs, closing=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_tag(tag, attrs, closing=False)
        self._handle_tag(tag, attrs, closing=True)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "details", "summary"}:
            self.tag_counts[f"{tag}:close"] += 1

    def _handle_tag(
        self, tag: str, attrs: list[tuple[str, str | None]], *, closing: bool
    ) -> None:
        attrs = dict(attrs)
        if tag in {"p", "details", "summary"}:
            self.tag_counts[f"{tag}:{'close' if closing else 'open'}"] += 1
        if not closing:
            if attrs.get("id"):
                self.ids.add(attrs["id"] or "")
            for attr in ("href", "src"):
                value = attrs.get(attr)
                if value:
                    self.hrefs.add(value)
                    if attr == "href":
                        self.external_link_targets.add(value)


def _markdown_references(text: str) -> set[str]:
    """Extract simple inline Markdown links and images."""
    return {
        match.group(1)
        for match in re.finditer(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)", text)
    }


def _markdown_link_targets(text: str) -> set[str]:
    """Extract Markdown hyperlinks, excluding image-only references."""
    return {
        match.group(1)
        for match in re.finditer(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)", text)
    }


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _probe_url(url: str) -> tuple[str, str | None]:
    """Check a URL with HEAD, retrying with a tiny ranged GET where needed."""
    headers = {"User-Agent": "ProfileReadmeLinkCheck/1.0"}
    request = urllib.request.Request(url, headers=headers, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=8):
            return url, None
    except urllib.error.HTTPError as exc:
        if exc.code not in {403, 405, 501}:
            return url, f"HTTP {exc.code}"
    except Exception as exc:
        return url, str(exc)

    request = urllib.request.Request(
        url, headers={**headers, "Range": "bytes=0-0"}, method="GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            response.read(1)
        return url, None
    except Exception as exc:
        if isinstance(exc, urllib.error.HTTPError):
            return url, f"HTTP {exc.code}"
        return url, str(exc)


def analyze(text: str, root: Path = ROOT, check_external: bool = False) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    for section in REQUIRED_SECTIONS:
        if section.casefold() not in text.casefold():
            errors.append(f"Bagian wajib hilang: '{section}'")

    parser = ReadmeParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:
        errors.append(f"HTML di README tidak dapat diparse: {exc}")

    for tag in ("p", "details", "summary"):
        opened = parser.tag_counts[f"{tag}:open"]
        closed = parser.tag_counts[f"{tag}:close"]
        if opened != closed:
            errors.append(f"Tag <{tag}> tidak seimbang: {opened} buka vs {closed} tutup")

    references = parser.hrefs | _markdown_references(text)
    root = root.resolve()
    for ref in sorted(references):
        parsed = urllib.parse.urlsplit(ref)
        if parsed.scheme in {"http", "https"}:
            if not parsed.netloc:
                errors.append(f"URL eksternal tidak valid: {ref}")
            continue
        if parsed.scheme or parsed.netloc or ref.startswith("mailto:"):
            continue

        if parsed.fragment:
            fragment = urllib.parse.unquote(parsed.fragment)
            if not parsed.path and fragment and fragment not in parser.ids:
                errors.append(f"Anchor lokal tidak ditemukan: #{fragment}")
        if parsed.path:
            target = (root / urllib.parse.unquote(parsed.path)).resolve()
            if not _is_within(target, root):
                errors.append(f"Referensi lokal keluar dari repo: {ref}")
            elif not target.exists():
                errors.append(f"Referensi lokal tidak ditemukan: {ref}")

    for line_no, line in enumerate(text.splitlines(), 1):
        if re.search(r"\b(TODO|FIXME|XXX)\b", line):
            warnings.append(f"Baris {line_no}: penanda tertinggal")
        if line != line.rstrip() and line.strip():
            warnings.append(f"Baris {line_no}: ada spasi di akhir baris")

    if check_external:
        link_targets = parser.external_link_targets | _markdown_link_targets(text)
        urls = sorted(
            ref for ref in link_targets
            if urllib.parse.urlsplit(ref).scheme in {"http", "https"}
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_probe_url, url) for url in urls]
            for future in as_completed(futures):
                url, problem = future.result()
                if problem:
                    message = f"Tautan eksternal perlu dicek: {url} ({problem})"
                    if problem in {"HTTP 404", "HTTP 410"}:
                        errors.append(message)
                    else:
                        warnings.append(message)

    return errors, warnings


def main() -> int:
    if not README.exists():
        print("README.md tidak ditemukan di root repo.", file=sys.stderr)
        return 1

    errors, warnings = analyze(
        README.read_text(encoding="utf-8"),
        check_external=os.getenv("CHECK_EXTERNAL_LINKS", "0").lower() in {"1", "true", "yes"},
    )
    print("=" * 60)
    print("Pemeriksaan Profile README — @superrrkyy")
    print("=" * 60)
    for warning in warnings:
        print(f"  [peringatan] {warning}")
    for error in errors:
        print(f"  [GAGAL]      {error}")
    if not errors and not warnings:
        print("  ✅ Semua pemeriksaan lulus tanpa catatan.")
    elif not errors:
        print(f"\n  ✅ Lulus, dengan {len(warnings)} peringatan (tidak memblokir CI).")
    else:
        print(f"\n  ❌ {len(errors)} masalah harus diperbaiki.")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
