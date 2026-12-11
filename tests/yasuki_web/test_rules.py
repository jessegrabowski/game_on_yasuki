from fastapi.testclient import TestClient

from yasuki_core.rulebook import Rulebook, RuleSection, compare_rulebooks
from yasuki_web.main import app
from yasuki_web.rules import (
    render_changes,
    render_edition_changes,
    render_paragraphs,
    render_rulebook,
    split_rows,
    text_html,
)

client = TestClient(app)


def section(id, title, parent=None, number=None, text=""):
    return RuleSection(id=id, number=number, title=title, parent=parent, page=1, text=text)


def rulebook(version, *sections):
    return Rulebook(
        name="test",
        title="Rules <draft>",
        version=version,
        status="draft",
        date="1 January 2026",
        sections=sections,
    )


CHAPTER = section("whats-new", "Changes from Onyx")
PLAYER = section("ch-ii", "The Player", number="II")
OLD = rulebook(
    "0.1",
    PLAYER,
    section("ii-1", "Turn order", parent="ch-ii", number="II.1", text="Gone."),
    section("ii-2", "Clan Alignment", parent="ch-ii", number="II.2", text="Use markup."),
    section("ii-2-1", "Deeper", parent="ii-2", number="II.2.1", text="Body."),
)
NEW = rulebook(
    "0.2",
    PLAYER,
    section(
        "ii-1",
        "Clan Alignment",
        parent="ch-ii",
        number="II.1",
        text="Use <b>no</b> markup; see [Control](#glossary-c16).\n\nExample: A Crab player.",
    ),
    section("ii-1-1", "Deeper", parent="ii-1", number="II.1.1", text="Body."),
)
CHANGES = compare_rulebooks(OLD, NEW)


def test_rulebook_page_links_cross_references_and_escapes_text():
    html = render_rulebook(NEW, [OLD, NEW], [])

    assert '<section class="rule rule-depth-1" id="ii-1"><h3>' in html
    assert 'see <a href="#glossary-c16">Control</a>.' in html
    assert "Use &lt;b&gt;no&lt;/b&gt; markup" in html
    assert "Rules &lt;draft&gt;" in html
    assert "Version 0.2 (draft), 1 January 2026." in html
    assert '<p class="rule-example">Example: A Crab player.</p>' in html
    assert "rule-change" not in html


def test_icon_tokens_draw_as_images_labelled_like_the_source():
    html = text_html("Open::bow:: pay :g2: <now> :not_an_icon:")

    assert html == (
        'Open:<img class="rule-icon silhouette icon-bow" src="/images/rulebook_icons/bow.webp" '
        'alt="[bow]" title="bow">: pay <img class="rule-icon icon-g2" '
        'src="/images/rulebook_icons/g2.webp" alt="[2 Gold]" title="2 Gold"> &lt;now&gt; '
        ":not_an_icon:"
    )


def test_emphasis_nests_and_closes_in_the_order_it_opened():
    assert text_html("*Example: **Open:** a 3\\*F bonus*") == (
        "<em>Example: <strong>Open:</strong> a 3*F bonus</em>"
    )
    assert text_html("***Declaration** Segment*") == (
        "<strong><em>Declaration</em></strong><em> Segment</em>"
    )


def test_emphasis_stays_out_of_an_icon_label_that_prints_an_asterisk():
    assert text_html("*Pay :gstar:*") == (
        '<em>Pay <img class="rule-icon icon-gstar" src="/images/rulebook_icons/gstar.webp" '
        'alt="[* Gold]" title="* Gold"></em>'
    )


def test_list_items_nest_by_indent_and_keep_their_printed_numbers():
    text = (
        "Assigned in two segments:\n\n1. Infantry\n\n  - Assign Attacking\n\n"
        "2. Cavalry\n\nThen the Defender.\n\nC. Third step\n\n- One\n\n- Two"
    )

    assert render_paragraphs(text) == (
        "<p>Assigned in two segments:</p>"
        '<ol><li value="1">Infantry<ul><li>Assign Attacking</li></ul></li>'
        '<li value="2">Cavalry</li></ol>'
        "<p>Then the Defender.</p>"
        '<ol type="A"><li value="3">Third step</li></ol>'
        "<ul><li>One</li><li>Two</li></ul>"
    )


def test_a_lettered_list_after_a_numbered_one_starts_a_list_of_its_own():
    assert render_paragraphs("1. One\n\nA. Two") == (
        '<ol><li value="1">One</li></ol><ol type="A"><li value="1">Two</li></ol>'
    )


def test_an_area_kind_line_draws_as_chips_and_other_italic_lines_stay_text():
    text = "*Out of play; communal*\n\n*In play* is not a kind line here."

    assert render_paragraphs(text) == (
        '<p class="area-kind"><span class="area-chip area-out-of-play">Out of play</span>'
        '<span class="area-chip area-communal">Communal</span></p>'
        "<p><em>In play</em> is not a kind line here.</p>"
    )


def test_italic_examples_and_glossary_letters_get_their_classes():
    glossary = section("glossary", "Specific Game Terms", number="XIV")
    letter = section("glossary-a", "A", parent="glossary")
    entry = section(
        "glossary-a1", "Ability", parent="glossary-a", number="A1", text="*Examples: x*"
    )
    book = rulebook("0.1", glossary, letter, entry)
    html = render_rulebook(book, [book], [])

    assert '<section class="rule rule-depth-1 rule-divider" id="glossary-a">' in html
    assert '<section class="rule rule-depth-2" id="glossary-a1">' in html
    assert '<p class="rule-example"><em>Examples: x</em></p>' in html
    assert '<span class="toc-number">XIV</span><span>Specific Game Terms</span>' in html


def test_contents_list_chapters_and_their_sections_only():
    contents = render_rulebook(NEW, [NEW], []).split("</nav>")[0]

    assert 'href="#ii-1"' in contents
    assert 'href="#ii-1-1"' not in contents


def test_revised_sections_show_this_version_beside_each_other_one():
    html = render_rulebook(NEW, [OLD, NEW], [CHANGES], CHAPTER)
    clan_alignment = html.split('id="ii-1"')[1].split("</section>")[0]
    deeper = html.split('id="ii-1-1"')[1]

    assert '<a href="/rules/test/0.1">0.1</a>' in html
    assert 'href="/rules/test/0.2/changes"' in html
    assert '<a class="rules-changes-link" href="/rules/test/0.2/edition-changes">Changes' in html
    assert 'class="revisions-toggle"' in clan_alignment
    assert '<div class="split-cell">Version 0.2 (current)</div>' in clan_alignment
    assert '<option value="0.1">0.1</option>' in clan_alignment
    assert (
        '<div class="split-row split-head">'
        '<div class="split-cell ins"><span class="chg">II.1</span> Clan Alignment</div>'
        '<div class="split-cell del"><span class="chg">II.2</span> Clan Alignment</div></div>'
    ) in clan_alignment
    assert '<span class="chg">no markup; see Control.</span>' in clan_alignment
    assert '<div class="split-cell del"><span class="chg">II.2.1</span> Deeper</div>' in deeper
    assert "revisions-toggle" not in html.split('id="ch-ii"')[1].split("</section>")[0]


def test_a_reworded_section_keeps_its_unchanged_heading_plain_beside_the_diff():
    old = rulebook("0.1", section("ii-1", "Clan Alignment", number="II.1", text="Old."))
    new = rulebook("0.2", section("ii-1", "Clan Alignment", number="II.1", text="New."))

    html = render_rulebook(new, [old, new], [compare_rulebooks(old, new)])

    assert (
        '<div class="split-row split-head">'
        '<div class="split-cell context">II.1 Clan Alignment</div>'
        '<div class="split-cell context">II.1 Clan Alignment</div></div>'
    ) in html


def test_edition_changes_page_links_rules_to_the_rulebook_and_items_to_itself():
    item = section(
        "whats-new-legal-clan-alignments",
        "Legal Clan Alignments",
        parent="whats-new",
        text="See [II.1 Clan Alignment](#ii-1) and [the list](#whats-new).",
    )

    html = render_edition_changes(NEW, [CHAPTER, item])

    assert "<h1>Changes from Onyx</h1>" in html
    assert '<a href="/rules/test/0.2#ii-1">II.1 Clan Alignment</a>' in html
    assert '<a href="#whats-new">the list</a>' in html


def test_split_rows_pair_changed_paragraphs_and_face_a_lone_one_with_a_blank():
    context = {"type": "context", "segments": []}
    removed = {"type": "del", "segments": []}
    added = {"type": "ins", "segments": []}

    assert split_rows([context, removed, added, removed]) == [
        (context, context),
        (added, removed),
        (None, removed),
    ]


def test_changes_page_lists_each_kind_of_change_against_its_version():
    html = render_changes(CHANGES)

    assert (
        '<h2>Removed</h2><ul class="rules-change-list"><li><a href="/rules/test/0.1#ii-1">' in html
    )
    assert 'II.2 &rarr; <a href="/rules/test/0.2#ii-1">II.1 Clan Alignment</a>' in html
    assert "<h2>Added</h2>" not in html
    assert '<section class="rule-reworded"><h3><a href="/rules/test/0.2#ii-1">' in html


def test_rules_routes():
    landing = client.get("/rules", follow_redirects=False)
    index = client.get("/rules/all")
    latest = client.get("/rules/three_dynasties")

    assert landing.headers["location"] == "/rules/three_dynasties"
    assert 'href="/rules/three_dynasties"' in index.text
    assert latest.status_code == 200
    assert 'href="/rules/all">Rules for other editions</a>' in latest.text
    assert 'id="ii-1"' in latest.text and 'href="#glossary-c16"' in latest.text
    assert "Content-Security-Policy" in latest.headers
    assert 'id="whats-new' not in latest.text
    assert client.get("/rules/three_dynasties/0.7").status_code == 200
    assert client.get("/rules/three_dynasties/0.8/edition-changes").status_code == 200
    assert client.get("/rules/three_dynasties/0.8/changes").status_code == 200
    assert client.get("/rules/three_dynasties/0.7/changes").status_code == 404
    assert client.get("/rules/three_dynasties/9.9").status_code == 404
    assert client.get("/rules/no_such_rulebook").status_code == 404
