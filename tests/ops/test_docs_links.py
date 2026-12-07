"""Relative links and anchors in README.md and docs/**/*.md resolve (no network: external URLs are skipped).

A link is checked when its target is relative: the file or directory must exist inside the repository, and
a ``#fragment`` pointing into a Markdown file (or into the same file) must match one of its headings, slugged
the way GitHub renders them, or an explicit ``<a id|name="…">`` anchor. Fenced code blocks and inline code
spans are ignored, so commands and examples quoted in the docs are never mistaken for links.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from urllib.parse import unquote

import pytest

from .support import REPO_ROOT


def markdown_files(root: Path = REPO_ROOT) -> list[Path]:
    files = sorted((root / "docs").rglob("*.md")) if (root / "docs").is_dir() else []
    readme = root / "README.md"
    return ([readme] if readme.is_file() else []) + files


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_HTML_ANCHOR = re.compile(r"""<a\s[^>]*?\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.I)
# [text](target "title") and ![alt](target); the text may hold one level of brackets (e.g. [`x`] or [a [b]]).
_INLINE_LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*(<[^>]*>|[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)")
_REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


@dataclass(frozen=True)
class Link:
    source: Path
    line: int
    target: str


def prose_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) outside fenced code blocks, with inline code spans blanked out."""
    lines: list[tuple[int, str]] = []
    fence: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        match = _FENCE.match(line)
        if fence is None and match:
            fence = match.group(1)
            continue
        if fence is not None:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            continue
        lines.append((number, _INLINE_CODE.sub(lambda m: " " * len(m.group(0)), line)))
    return lines


def links_in(path: Path) -> list[Link]:
    found: list[Link] = []
    for number, line in prose_lines(path.read_text(encoding="utf-8")):
        targets = [m.group(1) for m in _INLINE_LINK.finditer(line)]
        definition = _REFERENCE_DEFINITION.match(line)
        if definition:
            targets.append(definition.group(1))
        found.extend(Link(path, number, target.strip("<>")) for target in targets if target)
    return found


def _heading_text(raw: str) -> str:
    """The rendered text of a heading: links become their text, code and emphasis markers go."""
    text = re.sub(r"!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\([^)]*\)", r"\1", raw)
    text = re.sub(r"<[^>]+>", "", text)
    return text.replace("`", "").replace("*", "").replace("~~", "")


def github_slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower-case, drop punctuation (keep letters, digits, _ -), spaces → -."""
    text = unicodedata.normalize("NFC", _heading_text(heading)).strip().lower()
    text = "".join(ch for ch in text if ch in " -_" or unicodedata.category(ch)[0] in "LNM")
    return text.replace(" ", "-")


@cache
def anchors_of(path: Path) -> frozenset[str]:
    text = path.read_text(encoding="utf-8")
    anchors: set[str] = set(_HTML_ANCHOR.findall(text))
    seen: Counter[str] = Counter()
    previous = ""
    for _, line in prose_lines(text):
        heading: str | None = None
        match = _ATX_HEADING.match(line)
        if match:
            heading = match.group(2)
        elif (
            _SETEXT_UNDERLINE.match(line)
            and previous.strip()
            and not previous.lstrip().startswith(("-", "*", "|"))
        ):
            heading = previous.strip()
        previous = line
        if heading is None:
            continue
        slug = github_slug(heading)
        anchors.add(slug if seen[slug] == 0 else f"{slug}-{seen[slug]}")
        seen[slug] += 1
    return frozenset(anchors)


def problems(link: Link, root: Path = REPO_ROOT) -> str | None:
    target = link.target
    if not target or _SCHEME.match(target) or target.startswith("//"):
        return None  # external (http, https, mailto, …): not checked offline
    path_part, _, fragment = target.partition("#")
    path_part = unquote(path_part.split("?", 1)[0])
    if path_part.startswith("/"):
        resolved = (root / path_part.lstrip("/")).resolve()
    elif path_part:
        resolved = (link.source.parent / path_part).resolve()
    else:
        resolved = link.source.resolve()
    if not resolved.is_relative_to(root.resolve()):
        return f"{target}: points outside the repository"
    if not resolved.exists():
        return f"{target}: {resolved.relative_to(root.resolve())} does not exist"
    if (
        fragment
        and resolved.is_file()
        and resolved.suffix.lower() == ".md"
        and unquote(fragment).lower() not in {anchor.lower() for anchor in anchors_of(resolved)}
    ):
        return f"{target}: no heading or anchor #{fragment} in {resolved.relative_to(root.resolve())}"
    return None


FILES = markdown_files()


def test_the_checker_sees_the_documentation() -> None:
    names = {path.relative_to(REPO_ROOT).as_posix() for path in FILES}
    assert {"README.md", "docs/architecture/ARCHITECTURE.md", "docs/data/DATA_CARD.md"} <= names
    assert sum(len(links_in(path)) for path in FILES) >= 20


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_relative_links_and_anchors_resolve(path: Path) -> None:
    broken = [
        f"{link.source.relative_to(REPO_ROOT)}:{link.line}: {problem}"
        for link in links_in(path)
        if (problem := problems(link)) is not None
    ]
    assert not broken, "broken links:\n" + "\n".join(broken)


def test_checker_finds_broken_files_and_anchors_and_ignores_code(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "other.md").write_text(
        "# Other\n\n## 2.1 Cleaning rules (applied; each rule's count)\n\n## Repeat\n\n## Repeat\n\n"
        'Setext title\n------------\n\n<a id="custom"></a>\n'
    )
    page = tmp_path / "README.md"
    page.write_text(
        "\n".join(
            [
                "[ok](docs/other.md) [ok anchor](docs/other.md#21-cleaning-rules-applied-each-rules-count)",
                "[dup](docs/other.md#repeat-1) [setext](docs/other.md#setext-title)",
                "[html](docs/other.md#custom)",
                "[self](#title) [ext](https://example.com/nothing) [mail](mailto:a@example.com)",
                "[missing file](docs/missing.md) [missing anchor](docs/other.md#nope)",
                "[escape](../outside.md) `[in code](docs/missing-in-code.md)`",
                "```sh",
                "[in a fence](docs/missing-in-fence.md)",
                "```",
                "[ref]: docs/missing-ref.md",
                "# Title",
            ]
        )
    )
    found = [problems(link, root=tmp_path) for link in links_in(page)]
    reported = sorted(problem.split(":")[0] for problem in found if problem is not None)
    assert reported == [
        "../outside.md",
        "docs/missing-ref.md",
        "docs/missing.md",
        "docs/other.md#nope",
    ]


@pytest.mark.parametrize(
    ("heading", "slug"),
    [
        (
            "7. Security model (summary; full threat model in [`docs/x.md`](../x.md))",
            "7-security-model-summary-full-threat-model-in-docsxmd",
        ),
        (
            "5.2 Product rules: backtest, promotion, monitoring",
            "52-product-rules-backtest-promotion-monitoring",
        ),
        ("D1. SKU filter: 2,739 SKUs", "d1-sku-filter-2739-skus"),
        ("2026-12-07: library implementation (stage 1)", "2026-12-07-library-implementation-stage-1"),
        ("Café **bold** _under_score", "café-bold-_under_score"),
    ],
)
def test_github_slugs(heading: str, slug: str) -> None:
    assert github_slug(heading) == slug
