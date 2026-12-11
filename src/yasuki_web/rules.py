import re
from collections.abc import Callable, Sequence
from functools import cache
from html import escape
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from fastapi.responses import HTMLResponse, RedirectResponse

from yasuki_core.card_diff import unified_diff
from yasuki_core.rulebook import (
    EMPHASIS,
    ICON,
    ICONS,
    LINK,
    LIST_ITEM,
    Rulebook,
    RulebookChanges,
    RuleSection,
    available_rulebooks,
    compare_rulebooks,
    load_rulebook,
    plain_text,
    rulebook_versions,
    separate_edition_changes,
    without_emphasis,
)

router = APIRouter()

SHELL_PATH = Path(__file__).parent / "static" / "site" / "rules.html"
# The rulebook /rules redirects to.
CURRENT_RULEBOOK = "three_dynasties"
INDEX_URL = "/rules/all"
TITLE_SUFFIX = " &mdash; Game on, Yasuki!"
DEEPEST_HEADING = 5
DIFF_GUTTERS = {"del": "-", "ins": "+", "context": " "}
EXAMPLE = re.compile(r"^Examples?:")
# Each area of the game opens with an italic line naming its kind, ``*Out of play; communal*``,
# drawn as one chip per term.
AREA_KIND = re.compile(r"^\*([^*]+)\*$")
AREA_TERMS = frozenset({"in play", "out of play", "communal", "temporary"})
EMPHASIS_TAGS = {1: ("em",), 2: ("strong",), 3: ("strong", "em")}
ICON_URL = "/images/rulebook_icons/{token}.webp"
# The icons printed as black silhouettes: the bow, the attack and Fear icons, and the plain form of
# each keyword the rulebook also prints as a disc. They stand shorter than the round icons.
SILHOUETTES = frozenset(
    {"bow", "fear", "melee", "ranged"}
    | {token.removesuffix("_disc") for token in ICONS if token.endswith("_disc")}
)

_RulebookName = Annotated[str, PathParam(max_length=60, pattern=r"^[a-z0-9_]+$")]
_Version = Annotated[str, PathParam(max_length=20, pattern=r"^\d+(?:\.\d+)*$")]


def depths(sections: Sequence[RuleSection]) -> dict[str, int]:
    """How far each section sits below the top of the outline: chapters are 0."""
    depth: dict[str, int] = {}
    for section in sections:
        depth[section.id] = 0 if section.parent is None else depth[section.parent] + 1
    return depth


def version_url(rulebook: Rulebook) -> str:
    return f"/rules/{escape(rulebook.name)}/{escape(rulebook.version)}"


def version_label(rulebook: Rulebook) -> str:
    status = f" ({rulebook.status})" if rulebook.status else ""
    return f"Version {rulebook.version}{status}, {rulebook.date}"


def on_this_page(target: str) -> str:
    return f"#{target}"


def icon_image(match: re.Match[str]) -> str:
    """The image for a matched icon token, labelled as the source labels it, or the match."""
    token = match.group(1)
    label = ICONS.get(token)
    if label is None:
        return match.group(0)
    return (
        f'<img class="rule-icon{" silhouette" if token in SILHOUETTES else ""} icon-{token}" '
        f'src="{ICON_URL.format(token=token)}" '
        f'alt="[{escape(label)}]" title="{escape(label)}">'
    )


def emphasis_html(text: str) -> str:
    """
    ``text`` with its emphasis delimiters as ``<strong>`` and ``<em>`` tags, nested so that they
    close in the order they opened.
    """
    parts = []
    opened: list[str] = []
    cursor = 0
    for match in EMPHASIS.finditer(text):
        parts.append(text[cursor : match.start()])
        cursor = match.end()
        for tag in EMPHASIS_TAGS[len(match.group())]:
            if tag not in opened:
                parts.append(f"<{tag}>")
                opened.append(tag)
                continue
            start = opened.index(tag)
            inner = opened[start + 1 :]
            parts.extend(f"</{name}>" for name in reversed(opened[start:]))
            del opened[start:]
            parts.extend(f"<{name}>" for name in inner)
            opened.extend(inner)
    parts.append(text[cursor:])
    parts.extend(f"</{name}>" for name in reversed(opened))
    return "".join(parts).replace("\\*", "*")


def text_html(text: str) -> str:
    """Escape ``text`` as HTML, drawing its icon tokens as their images and its emphasis as tags."""
    return ICON.sub(icon_image, emphasis_html(escape(text)))


def linked_html(text: str, href: Callable[[str], str] = on_this_page) -> str:
    """
    Escape ``text`` as HTML, turning its cross-reference links into anchors to ``href(id)`` and its
    icon tokens into images.
    """
    parts = []
    cursor = 0
    for match in LINK.finditer(text):
        wording, target = match.groups()
        parts.append(text_html(text[cursor : match.start()]))
        parts.append(f'<a href="{escape(href(target))}">{text_html(wording)}</a>')
        cursor = match.end()
    parts.append(text_html(text[cursor:]))
    return "".join(parts)


def area_terms(text: str) -> list[str] | None:
    """The terms of an area's kind line, such as ``*Out of play; communal*``, or None."""
    match = AREA_KIND.match(text)
    if match is None:
        return None
    terms = [term.strip() for term in match.group(1).split(";")]
    return terms if all(term.lower() in AREA_TERMS for term in terms) else None


def render_area_chips(terms: Sequence[str]) -> str:
    chips = "".join(
        f'<span class="area-chip area-{term.lower().replace(" ", "-")}">'
        f"{escape(term[0].upper() + term[1:])}</span>"
        for term in terms
    )
    return f'<p class="area-kind">{chips}</p>'


def render_paragraph(text: str, href: Callable[[str], str] = on_this_page) -> str:
    terms = area_terms(text)
    if terms is not None:
        return render_area_chips(terms)
    example = EXAMPLE.match(without_emphasis(text)) is not None
    opening = '<p class="rule-example">' if example else "<p>"
    return f"{opening}{linked_html(text, href)}</p>"


def list_opening(item: re.Match[str]) -> str:
    if item["letter"]:
        return '<ol type="A">'
    return "<ol>" if item["number"] else "<ul>"


def list_item_html(item: re.Match[str], href: Callable[[str], str]) -> str:
    """An item's ``<li>``, left open for a list nested in it, numbered as the source numbers it."""
    if item["letter"]:
        value = f' value="{ord(item["letter"]) - ord("A") + 1}"'
    elif item["number"]:
        value = f' value="{item["number"]}"'
    else:
        value = ""
    return f"<li{value}>{linked_html(item['text'], href)}"


def render_paragraphs(text: str, href: Callable[[str], str] = on_this_page) -> str:
    """
    A section's text as HTML: its paragraphs, and its runs of list items as lists, nested by their
    indent.
    """
    parts = []
    lists: list[tuple[str, str]] = []

    def close(depth: int) -> None:
        while len(lists) > depth:
            parts.append(f"</li></{lists.pop()[1]}>")

    for paragraph in text.split("\n\n"):
        if not paragraph:
            continue
        item = LIST_ITEM.match(paragraph)
        if item is None:
            close(0)
            parts.append(render_paragraph(paragraph, href))
            continue
        depth = len(item["indent"]) // 2 + 1
        opening = list_opening(item)
        tag = "ol" if item["number"] or item["letter"] else "ul"
        close(depth)
        if len(lists) == depth and lists[-1][0] != opening:
            close(depth - 1)
        if len(lists) == depth:
            parts.append("</li>")
        while len(lists) < depth:
            parts.append(opening)
            lists.append((opening, tag))
        parts.append(list_item_html(item, href))
    close(0)
    return "".join(parts)


def diff_rows(old_text: str, new_text: str) -> list[dict]:
    """The word-level diff rows from ``old_text`` to ``new_text``, one paragraph per line."""
    return unified_diff(
        plain_text(old_text).replace("\n\n", "\n"), plain_text(new_text).replace("\n\n", "\n")
    )


def render_segments(segments: Sequence[dict]) -> str:
    return "".join(
        f'<span class="chg">{escape(segment["text"])}</span>'
        if segment["kind"] == "chg"
        else escape(segment["text"])
        for segment in segments
    )


def render_diff(old_text: str, new_text: str) -> str:
    """A unified diff of two versions of a section's wording, one paragraph per row."""
    return "".join(
        f'<div class="diff-row {row["type"]}"><span class="diff-gutter">'
        f'{DIFF_GUTTERS[row["type"]]}</span><span class="diff-text">'
        f"{render_segments(row['segments'])}</span></div>"
        for row in diff_rows(old_text, new_text)
    )


def split_rows(rows: Sequence[dict]) -> list[tuple[dict | None, dict | None]]:
    """
    Pair unified diff rows side by side, as (``ins`` or context, ``del`` or context).

    A changed paragraph's removed and added rows share a line, and a paragraph only one side has
    faces a blank.
    """
    pairs: list[tuple[dict | None, dict | None]] = []
    removed: list[dict] = []
    added: list[dict] = []

    def flush() -> None:
        for index in range(max(len(added), len(removed))):
            pairs.append(
                (
                    added[index] if index < len(added) else None,
                    removed[index] if index < len(removed) else None,
                )
            )
        added.clear()
        removed.clear()

    for row in rows:
        if row["type"] == "context":
            flush()
            pairs.append((row, row))
        elif row["type"] == "del":
            if added:
                flush()
            removed.append(row)
        else:
            added.append(row)
    flush()
    return pairs


def render_cell(row: dict | None) -> str:
    if row is None:
        return '<div class="split-cell empty"></div>'
    return f'<div class="split-cell {row["type"]}">{render_segments(row["segments"])}</div>'


def heading_line(section: RuleSection) -> str:
    return f"{section.number} {section.title}" if section.number else section.title


def render_split(
    section: RuleSection, other: Rulebook, counterpart: RuleSection, shown: bool
) -> str:
    """
    This version of a section on the left, ``other``'s on the right, aligned by paragraph, with
    the heading diffed like the text.
    """
    heading = split_rows(diff_rows(heading_line(counterpart), heading_line(section)))
    rows = split_rows(diff_rows(counterpart.text, section.text))
    hidden = "" if shown else " hidden"
    return (
        f'<div class="revision-diff" data-version="{escape(other.version)}"{hidden}>'
        + "".join(
            f'<div class="split-row split-head">{render_cell(current)}{render_cell(previous)}</div>'
            for current, previous in heading
        )
        + "".join(
            f'<div class="split-row">{render_cell(current)}{render_cell(previous)}</div>'
            for current, previous in rows
        )
        + "</div>"
    )


def render_revisions(
    section: RuleSection, label: str, counterparts: Sequence[tuple[Rulebook, RuleSection]]
) -> str:
    """The hidden side-by-side view of a section against each version that words it differently."""
    options = "".join(
        f'<option value="{escape(other.version)}">{escape(other.version)}</option>'
        for other, _ in counterparts
    )
    diffs = "".join(
        render_split(section, other, counterpart, shown=index == 0)
        for index, (other, counterpart) in enumerate(counterparts)
    )
    return (
        '<div class="revision-view" hidden><div class="split-row revision-pick">'
        f'<div class="split-cell">{escape(label)}</div>'
        '<label class="split-cell">Version <select class="revision-select">'
        f"{options}</select></label></div>{diffs}</div>"
    )


def render_section(
    section: RuleSection,
    depth: int,
    label: str,
    counterparts: Sequence[tuple[Rulebook, RuleSection]] = (),
) -> str:
    level = min(depth + 2, DEEPEST_HEADING)
    number = f'<span class="rule-number">{escape(section.number)}</span> ' if section.number else ""
    toggle = (
        ' <button class="revisions-toggle" type="button" aria-expanded="false">'
        "See revisions</button>"
        if counterparts
        else ""
    )
    paragraphs = render_paragraphs(section.text)
    revisions = render_revisions(section, label, counterparts) if counterparts else ""
    # Below a chapter, only the glossary's letters go unnumbered: they divide it, holding no rule.
    divider = " rule-divider" if depth and section.number is None else ""
    return (
        f'<section class="rule rule-depth-{depth}{divider}" id="{escape(section.id)}">'
        f'<h{level}><a class="rule-anchor" href="#{escape(section.id)}">{number}'
        f"{text_html(section.title)}</a>{toggle}</h{level}>"
        f'<div class="rule-text">{paragraphs}</div>{revisions}</section>'
    )


def render_contents(sections: Sequence[RuleSection], depth: dict[str, int]) -> str:
    items = "".join(
        f'<li class="toc-depth-{depth[section.id]}"><a href="#{escape(section.id)}">'
        f'<span class="toc-number">{escape(section.number or "")}</span>'
        f"<span>{text_html(section.title)}</span></a></li>"
        for section in sections
        if depth[section.id] <= 1
    )
    return f'<nav class="rules-toc" aria-label="Contents"><ol>{items}</ol></nav>'


def render_versions(
    rulebook: Rulebook, versions: Sequence[Rulebook], edition_changes: RuleSection | None
) -> str:
    """The links to every version of the rulebook, to what this version changed, and to what the
    edition changed when ``edition_changes`` heads that chapter."""
    links = " &middot; ".join(
        f'<span class="rules-current">{escape(other.version)}</span>'
        if other.version == rulebook.version
        else f'<a href="{version_url(other)}">{escape(other.version)}</a>'
        for other in versions
    )
    is_first = versions[0].version == rulebook.version
    changed = (
        ""
        if is_first
        else f' <a class="rules-changes-link" href="{version_url(rulebook)}/changes">'
        f"What changed in {escape(rulebook.version)}</a>"
    )
    edition = (
        f' <a class="rules-changes-link" href="{version_url(rulebook)}/edition-changes">'
        f"{escape(edition_changes.title)}</a>"
        if edition_changes
        else ""
    )
    return f'<p class="rules-versions">Versions: {links}{changed}{edition}</p>'


def render_rulebook(
    rulebook: Rulebook,
    versions: Sequence[Rulebook],
    comparisons: Sequence[RulebookChanges],
    edition_changes: RuleSection | None = None,
) -> str:
    """
    The rulebook's page body: its contents beside every section, each anchored by its id.

    ``comparisons`` pair ``rulebook`` (their ``new``) with other versions (their ``old``), in the
    order a section's revision view offers them. A section any of them numbers or words differently
    can be shown side by side with it.
    """
    depth = depths(rulebook.sections)
    counterparts: dict[str, list[tuple[Rulebook, RuleSection]]] = {}
    for comparison in comparisons:
        for revision in comparison.revised:
            counterparts.setdefault(revision.new.id, []).append((comparison.old, revision.old))
    is_latest = versions[-1].version == rulebook.version
    label = f"Version {rulebook.version}{' (current)' if is_latest else ''}"
    body = "".join(
        render_section(section, depth[section.id], label, counterparts.get(section.id, ()))
        for section in rulebook.sections
    )
    return (
        f'<main class="rules-page">{render_contents(rulebook.sections, depth)}'
        f'<article class="rules-body"><header class="rules-title"><h1>{escape(rulebook.title)}</h1>'
        f'<a class="rules-editions-link" href="{INDEX_URL}">Rules for other editions</a></header>'
        f'<p class="doc-lead">{escape(version_label(rulebook))}.</p>'
        f"{render_versions(rulebook, versions, edition_changes)}{body}</article></main>"
    )


def section_link(rulebook: Rulebook, section: RuleSection) -> str:
    number = f"{section.number} " if section.number else ""
    return (
        f'<a href="{version_url(rulebook)}#{escape(section.id)}">'
        f"{escape(number)}{text_html(section.title)}</a>"
    )


def render_changes(changes: RulebookChanges) -> str:
    """Every section the newer version added, removed, renumbered or reworded."""
    old, new = changes.old, changes.new
    renumbered = [
        revision
        for revision in changes.revised
        if revision.old.number and revision.old.number != revision.new.number
    ]
    reworded = [
        revision
        for revision in changes.revised
        if plain_text(revision.old.text) != plain_text(revision.new.text)
    ]
    groups = [
        ("Added", [section_link(new, section) for section in changes.added]),
        ("Removed", [section_link(old, section) for section in changes.removed]),
        (
            "Renumbered",
            [
                f"{escape(revision.old.number or '')} &rarr; {section_link(new, revision.new)}"
                for revision in renumbered
            ],
        ),
    ]
    lists = "".join(
        f'<h2>{title}</h2><ul class="rules-change-list">'
        + "".join(f"<li>{item}</li>" for item in items)
        + "</ul>"
        for title, items in groups
        if items
    )
    diffs = "".join(
        f'<section class="rule-reworded"><h3>{section_link(new, revision.new)}</h3>'
        f'<div class="diff">{render_diff(revision.old.text, revision.new.text)}</div></section>'
        for revision in reworded
    )
    return (
        f'<main class="doc rules-changes"><h1>What changed in version {escape(new.version)}</h1>'
        f'<p class="doc-lead">{escape(new.title)}: <a href="{version_url(new)}">'
        f"{escape(version_label(new))}</a>, compared with "
        f'<a href="{version_url(old)}">{escape(version_label(old))}</a>.</p>'
        f"{lists}{f'<h2>Reworded</h2>{diffs}' if diffs else ''}</main>"
    )


def render_edition_changes(rules: Rulebook, chapter: Sequence[RuleSection]) -> str:
    """
    The rulebook's chapter of changes from the edition before it, as a page of its own.

    Links to rules go to the rulebook page of the same version.
    """
    heading, *items = chapter
    own = {section.id for section in chapter}

    def href(target: str) -> str:
        return f"#{target}" if target in own else f"{version_url(rules)}#{target}"

    body = "".join(
        f'<section class="rule" id="{escape(item.id)}"><h2>{text_html(item.title)}</h2>'
        f"{render_paragraphs(item.text, href)}</section>"
        for item in items
    )
    return (
        f'<main class="doc rules-changes"><h1>{escape(heading.title)}</h1>'
        f'<p class="doc-lead">{escape(rules.title)}: <a href="{version_url(rules)}">'
        f"{escape(version_label(rules))}</a>.</p>{body}</main>"
    )


def render_index(latest: Sequence[Rulebook]) -> str:
    items = "".join(
        f'<li><a href="/rules/{escape(rulebook.name)}">{escape(rulebook.title)}</a> '
        f'<span class="rules-version">{escape(version_label(rulebook))}</span></li>'
        for rulebook in latest
    )
    return f'<main class="doc"><h1>Rules</h1><ul class="rules-index">{items}</ul></main>'


def page(title: str, body: str) -> str:
    shell = SHELL_PATH.read_text(encoding="utf-8")
    return shell.replace("<!--TITLE-->", escape(title) + TITLE_SUFFIX).replace("<!--BODY-->", body)


def previous_version(name: str, version: str) -> str | None:
    versions = rulebook_versions(name)
    index = versions.index(version)
    return versions[index - 1] if index else None


def checked_version(name: str, version: str | None) -> str:
    """``version`` of rulebook ``name``, or its latest when None; 404 when either is unknown."""
    versions = rulebook_versions(name) if name in available_rulebooks() else ()
    if not versions:
        raise HTTPException(status_code=404, detail=f"No rulebook named '{name}'")
    if version is None:
        return versions[-1]
    if version not in versions:
        raise HTTPException(status_code=404, detail=f"No version {version} of '{name}'")
    return version


def rules_and_edition_changes(name: str, version: str) -> tuple[Rulebook, tuple[RuleSection, ...]]:
    return separate_edition_changes(load_rulebook(name, version))


def changes_since_previous(name: str, version: str) -> RulebookChanges | None:
    previous = previous_version(name, version)
    if previous is None:
        return None
    return compare_rulebooks(
        rules_and_edition_changes(name, previous)[0], rules_and_edition_changes(name, version)[0]
    )


@cache
def rulebook_page(name: str, version: str) -> str:
    rulebook, chapter = rules_and_edition_changes(name, version)
    versions = [rules_and_edition_changes(name, other)[0] for other in rulebook_versions(name)]
    comparisons = [
        compare_rulebooks(other, rulebook)
        for other in reversed(versions)
        if other.version != rulebook.version
    ]
    body = render_rulebook(rulebook, versions, comparisons, chapter[0] if chapter else None)
    return page(f"{rulebook.title}, version {rulebook.version}", body)


@cache
def changes_page(name: str, version: str) -> str:
    changes = changes_since_previous(name, version)
    if changes is None:
        raise HTTPException(status_code=404, detail=f"Version {version} is the first of '{name}'")
    return page(f"What changed in {changes.new.title} {version}", render_changes(changes))


@cache
def edition_changes_page(name: str, version: str) -> str:
    rules, chapter = rules_and_edition_changes(name, version)
    if not chapter:
        raise HTTPException(status_code=404, detail=f"'{name}' {version} lists no edition changes")
    return page(f"{chapter[0].title}, version {version}", render_edition_changes(rules, chapter))


@router.get("/rules")
async def current_rulebook() -> RedirectResponse:
    return RedirectResponse(f"/rules/{CURRENT_RULEBOOK}")


@router.get(INDEX_URL, response_class=HTMLResponse)
async def rules_index() -> str:
    latest = [load_rulebook(name, rulebook_versions(name)[-1]) for name in available_rulebooks()]
    return page("Rules", render_index(latest))


@router.get("/rules/{name}", response_class=HTMLResponse)
async def latest_rulebook(name: _RulebookName) -> str:
    return rulebook_page(name, checked_version(name, None))


@router.get("/rules/{name}/{version}", response_class=HTMLResponse)
async def rulebook_version(name: _RulebookName, version: _Version) -> str:
    return rulebook_page(name, checked_version(name, version))


@router.get("/rules/{name}/{version}/changes", response_class=HTMLResponse)
async def rulebook_changes(name: _RulebookName, version: _Version) -> str:
    return changes_page(name, checked_version(name, version))


@router.get("/rules/{name}/{version}/edition-changes", response_class=HTMLResponse)
async def rulebook_edition_changes(name: _RulebookName, version: _Version) -> str:
    return edition_changes_page(name, checked_version(name, version))
