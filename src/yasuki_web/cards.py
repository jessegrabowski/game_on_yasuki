from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from typing import Annotated
from asyncio import to_thread
import logging

from yasuki_core.image_match import match_art_hashes, match_image_hashes
from yasuki_core.database import (
    query_cards_page,
    query_random_cards,
    get_card_by_id,
    get_prints_by_card_id,
    get_card_revisions,
    get_cards_by_names,
    query_all_sets,
    query_formats_ordered,
    query_all_decks,
    query_clans_filtered,
    query_all_types,
    query_types_by_deck,
    get_card_backs,
    load_search_vocabulary,
    query_search_records,
)
from yasuki_core.search.parse import field_query, parse_query
from yasuki_core.search.query import SearchQuery, combine, predicate_json
from yasuki_core.search.vocabulary import Vocabulary
from yasuki_core.card_art import back_era_for_set, classify, load_art_layout
from yasuki_core.card_diff import unified_diff
from yasuki_core.card_identity import name_index, resolve_name
from yasuki_web.rate_limit import limiter

logger = logging.getLogger(__name__)
router = APIRouter()

# Baseline per-IP throttle for the read endpoints that hit the database. The search endpoint keeps a
# tighter limit and the name-lookup a looser one; everything else shares this default.
_READ_RATE_LIMIT = "120/minute"

# The deck_type enum values; used to reject unknown deck filters with a 422 rather than letting the
# Postgres enum cast fail as a 500.
_VALID_DECKS = {"Fate", "Dynasty", "Pre-Game", "Other"}


@router.get("/cards")
@limiter.limit("60/minute")
async def list_cards(
    request: Request,
    search: Annotated[
        str | None,
        Query(
            max_length=500,
            description="Search query (supports Scryfall-style syntax: clan:Crane type:personality force>3)",
        ),
    ] = None,
    deck: Annotated[str | None, Query(description="Filter by deck type: dynasty or fate")] = None,
    clan: Annotated[str | None, Query(description="Filter by specific clan")] = None,
    card_type: Annotated[str | None, Query(description="Filter by card type")] = None,
    format: Annotated[
        str | None, Query(description="Filter by format legality (e.g., Ivory Edition)")
    ] = None,
    sort: Annotated[
        str, Query(description="Sort column: name, force, chi, gold_cost, focus, etc.")
    ] = "name",
    order: Annotated[str, Query(description="Sort direction: asc or desc")] = "asc",
    limit: Annotated[int, Query(ge=1, le=1000, description="Maximum number of results")] = 100,
    offset: Annotated[int, Query(ge=0, description="Offset for pagination")] = 0,
):
    """
    List cards with optional filtering and pagination.

    The search parameter supports Scryfall-style query syntax:
    - Plain text searches name and rules text
    - clan:Crane, c:Crane: filter by clan
    - type:personality, t:personality: filter by type
    - force>3, chi>=2, gold<=3: numeric comparisons
    - is:unique, is:cavalry, is:shadowlands: keyword/trait filters
    - !"exact name": exact whole-name match
    - -type:event: negation
    - a OR b, (a b) OR (c d): OR logic and parenthesised grouping

    The deck, clan, card_type and format query params are each a constraint ANDed with the parsed
    search query. A search naming anything that does not exist returns no cards and lists why in
    ``problems``.
    """
    try:
        vocabulary = await to_thread(load_search_vocabulary)
        query = combine(
            parse_query(search or "", vocabulary),
            _field_filters(vocabulary, deck=deck, clan=clan, card_type=card_type, format=format),
        )
        if query.problems:
            results, total = [], 0
        else:
            results, total = await to_thread(
                query_cards_page,
                query,
                limit=limit,
                offset=offset,
                sort=sort,
                order=order,
            )

        return {
            "cards": results,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + limit < total,
            "problems": list(query.problems),
        }

    except Exception as e:
        logger.error(f"Error listing cards: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve cards")


@router.get("/search/parse")
@limiter.limit(_READ_RATE_LIMIT)
async def parse_search(
    request: Request,
    q: Annotated[str, Query(max_length=500, description="Search query to parse")] = "",
):
    """
    Parse a search query for a client that evaluates it against cards it already holds.

    Returns the query's predicate as :func:`~yasuki_core.search.query.predicate_json` encodes it,
    null when the query places no condition, and the ``problems`` that make it invalid. An invalid
    query's predicate matches nothing. The whole-query settings, ``include:`` and the active format,
    are left out, since they choose which cards a database search shows.
    """
    try:
        query = parse_query(q, await to_thread(load_search_vocabulary))
        return {"predicate": predicate_json(query.predicate), "problems": list(query.problems)}
    except Exception as e:
        logger.error(f"Error parsing search: {e}")
        raise HTTPException(status_code=500, detail="Failed to parse search")


@router.get("/search/records")
@limiter.limit(_READ_RATE_LIMIT)
async def search_records(
    request: Request,
    card_id: Annotated[list[str], Query(description="Card ids to fetch (repeatable)")] = [],
):
    """
    Fetch the search record of each card, which a parsed predicate is evaluated against.

    Records are those :func:`~yasuki_core.database.query_search_records` builds. An id with no card
    is absent.
    """
    if len(card_id) > 200:
        raise HTTPException(status_code=400, detail="Too many card ids (max 200)")
    try:
        return {"records": await to_thread(query_search_records, card_id)}
    except Exception as e:
        logger.error(f"Error fetching search records: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve search records")


@router.get("/cards/lookup")
@limiter.limit("500/minute")
async def lookup_cards_by_name(
    request: Request,
    name: Annotated[list[str], Query(description="Card names to look up (repeatable)")] = [],
    set_name: Annotated[
        list[str],
        Query(
            alias="set",
            description="The set each name's decklist line gives, aligned with name; empty for none",
        ),
    ] = [],
):
    """
    Look up cards by name for deck import.

    Resolves each name as :func:`~yasuki_core.card_identity.resolve_name` does, the set its line
    gives telling apart cards that share a title, and returns the card it names with its full list
    of prints, each with the ``era`` and ``layout_type`` of its art window. A card is keyed by its
    name lowercased, followed by `` [Set]`` when a set was given. A name no card answers to is
    absent.
    """
    if len(name) > 200:
        raise HTTPException(status_code=400, detail="Too many names (max 200)")
    if set_name and len(set_name) != len(name):
        raise HTTPException(status_code=400, detail="Give one set per name, or none")
    try:
        cards = await to_thread(_cards_with_layout, name)
        index = name_index(cards)
        by_name = {}
        for requested, requested_set in zip(name, set_name or [""] * len(name)):
            card = resolve_name(index, requested, requested_set or None)
            if card is not None:
                key = requested.lower() + (f" [{requested_set}]" if requested_set else "")
                by_name[key] = card
        return {"cards": by_name, "found": len(cards)}
    except Exception as e:
        logger.error(f"Error looking up cards by name: {e}")
        raise HTTPException(status_code=500, detail="Failed to look up cards")


# The deck builder matches a sheet in batches of _MAX_DIGESTS images to show its progress
# (MATCH_BATCH in pdf-import.js), so one import of a 100-card sheet with art swaps is up to 10
# requests.
_MATCH_RATE_LIMIT = "120/minute"
_MAX_DIGESTS = 20


class ImageHashes(BaseModel):
    digests: list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(max_length=_MAX_DIGESTS)


@router.post("/cards/match-images")
@limiter.limit(_MATCH_RATE_LIMIT)
async def match_card_images(request: Request, hashes: ImageHashes):
    """
    Identify card images by perceptual hash, for importing a deck from a sheet of card images.

    Each digest is a :func:`~yasuki_core.image_hash.dhash`, which the client computes from the
    image's pixels, so no image is uploaded. The response's ``matches`` holds, per digest and in
    order, the nearest printing and its ``distance`` in bits. The nearest printing is returned
    however far it is, and the client decides what distance counts as the same card.
    """
    try:
        return {"matches": await to_thread(match_image_hashes, hashes.digests)}
    except Exception as e:
        logger.error(f"Error matching card images: {e}")
        raise HTTPException(status_code=500, detail="Failed to match card images")


@router.post("/cards/match-art")
@limiter.limit(_MATCH_RATE_LIMIT)
async def match_card_art(request: Request, hashes: ImageHashes):
    """
    Identify the card an image's art came from, for rebuilding an art swap found in an imported
    sheet of card images.

    Each digest is the :func:`~yasuki_core.image_hash.dhash` of an image's art window, cut as
    :func:`~yasuki_core.card_art.art_hash_box` cuts it with the ``art_rect`` that
    ``/cards/match-images`` gave for the image's frame. The response's ``matches`` holds, per
    digest and in order, the printing with the nearest art, its ``distance``, and the
    ``runner_up_distance`` of the nearest other card.
    """
    try:
        return {"matches": await to_thread(match_art_hashes, hashes.digests)}
    except Exception as e:
        logger.error(f"Error matching card art: {e}")
        raise HTTPException(status_code=500, detail="Failed to match card art")


def _annotate_layout(card: dict, prints: list[dict]) -> list[dict]:
    """Annotate a card's prints with their art-swap (era, layout_type) so the browser canvas can
    look up the art rect without reimplementing era classification."""
    for print_info in prints:
        set_name = print_info.get("set_name", "")
        era, layout_type = classify(card, set_name)
        print_info["era"] = era
        print_info["layout_type"] = layout_type
        print_info["back_era"] = back_era_for_set(set_name)
    return prints


def _prints_with_layout(card: dict, card_id: str) -> list[dict]:
    return _annotate_layout(card, get_prints_by_card_id(card_id))


def _cards_with_layout(names: list[str]) -> list[dict]:
    cards = get_cards_by_names(names)
    for card in cards:
        _annotate_layout(card, card["prints"])
    return cards


def _keywords_by_revision(revisions: list[dict]) -> list[list[str]]:
    """Each revision's keyword list: its own, or that of the newest earlier revision giving one."""
    keywords: list[list[str]] = []
    in_force: list[str] = []
    for revision in revisions:
        if revision["keywords"] is not None:
            in_force = revision["keywords"]
        keywords.append(in_force)
    return keywords


@router.get("/cards/{card_id}")
@limiter.limit(_READ_RATE_LIMIT)
async def get_card(
    request: Request,
    card_id: Annotated[str, Path(max_length=200, pattern=r"^[\w\s\-\.\,\'\!\(\)]+$")],
):
    """
    Get detailed information about a specific card.

    Includes all print variations with their set codes and image paths.
    """
    try:
        card = await to_thread(get_card_by_id, card_id)
        if not card:
            raise HTTPException(status_code=404, detail=f"Card '{card_id}' not found")

        prints = await to_thread(_prints_with_layout, card, card_id)

        # The other face of a double-faced card, so the page can flip to its stats/text.
        back = None
        if card.get("back_card_id"):
            back = await to_thread(get_card_by_id, card["back_card_id"])

        # Errata history, oldest first; empty for cards that were never errata'd. The card's `text`
        # is already the current revision, so the page shows the latest by default and can walk
        # back. Each prior revision carries a word-level diff against the current text for the
        # compare view, and one against the current keywords, empty when they match.
        revisions = await to_thread(get_card_revisions, card_id)
        if revisions:
            current_text = revisions[-1]["rules_text"]
            keywords = _keywords_by_revision(revisions)
            for rev, rev_keywords in zip(revisions[:-1], keywords):
                rev["diff"] = unified_diff(rev["rules_text"], current_text)
                rev["keyword_diff"] = (
                    []
                    if rev_keywords == keywords[-1]
                    else unified_diff(", ".join(rev_keywords), ", ".join(keywords[-1]))
                )

        return {
            "card": card,
            "prints": prints,
            "print_count": len(prints),
            "back": back,
            "revisions": revisions,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving card {card_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve card details")


@router.get("/sets")
@limiter.limit(_READ_RATE_LIMIT)
async def list_sets(request: Request):
    """
    List all card sets available in the database.

    Returns set names that can be used for filtering cards by expansion.
    """
    try:
        sets = await to_thread(query_all_sets)
        return {
            "sets": sets,
            "count": len(sets),
        }
    except Exception as e:
        logger.error(f"Error listing sets: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve sets")


# The cross-arc formats that sit outside the storyline timeline (no legal_from), in display order.
# Unlike the arcs, which are ordered by the database, this short set is fixed and never grows.
OTHER_ORDER = ["Modern", "Legacy", "Not Legal (Proxy)", "Unreleased"]


@router.get("/formats")
@limiter.limit(_READ_RATE_LIMIT)
async def list_formats(request: Request):
    """
    List all game formats in chronological order.

    Returns arc formats (story arcs by release date) followed by
    cross-arc formats like Modern and Legacy.
    """
    try:
        rows = await to_thread(query_formats_ordered)
        arcs = [r["name"] for r in rows if r["legal_from"] is not None]
        present = {r["name"] for r in rows}
        other = [f for f in OTHER_ORDER if f in present]
        return {
            "formats": arcs + other,
            "arcs": arcs,
            "other": other,
            "count": len(arcs) + len(other),
        }
    except Exception as e:
        logger.error(f"Error listing formats: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve formats")


@router.get("/decks")
@limiter.limit(_READ_RATE_LIMIT)
async def list_deck_types(request: Request):
    """
    List available deck types (Dynasty, Fate).

    In L5R, each player has two decks with different card types.
    """
    try:
        deck_types = await to_thread(query_all_decks)
        return {
            "deck_types": deck_types,
            "count": len(deck_types),
        }
    except Exception as e:
        logger.error(f"Error listing deck types: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve deck types")


def _field_filters(
    vocabulary: Vocabulary,
    *,
    deck: str | None = None,
    clan: str | None = None,
    card_type: str | None = None,
    format: str | None = None,
) -> SearchQuery:
    """AND one filter per form control the request supplied."""
    controls = (("deck", deck), ("clan", clan), ("type", card_type), ("format", format))
    return combine(*(field_query(field, value, vocabulary) for field, value in controls if value))


@router.get("/clans")
@limiter.limit(_READ_RATE_LIMIT)
async def list_clans(
    request: Request,
    card_type: Annotated[
        str | None, Query(description="Restrict to clans with a card of this type")
    ] = None,
    format: Annotated[
        str | None, Query(description="Restrict to clans legal in this format")
    ] = None,
):
    """List the clans available in the card database.

    With ``card_type`` and/or ``format`` supplied, the list narrows to clans that have at least one
    matching card, so the deck builder can offer only the clans selectable under the other active
    filters."""
    try:
        vocabulary = await to_thread(load_search_vocabulary)
        query = _field_filters(vocabulary, card_type=card_type, format=format)
        clans = [] if query.problems else await to_thread(query_clans_filtered, query)
        return {"clans": clans, "count": len(clans), "problems": list(query.problems)}
    except Exception as e:
        logger.error(f"Error listing clans: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve clans")


@router.get("/card-backs")
@limiter.limit(_READ_RATE_LIMIT)
async def list_card_backs(request: Request):
    """
    List the generic card backs, nested as ``{deck: {era: image_path}}``.

    The deck builder uses these to show a card's reverse when it has no printed back face.
    """
    try:
        backs = await to_thread(get_card_backs)
        nested: dict[str, dict[str, str]] = {}
        for (deck, era), image_path in backs.items():
            nested.setdefault(deck, {})[era] = image_path
        return {"backs": nested}
    except Exception as e:
        logger.error(f"Error listing card backs: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve card backs")


@router.get("/art-layout")
@limiter.limit(_READ_RATE_LIMIT)
async def art_layout(request: Request):
    """The art-swap layout data (rects, era bands, layout map) shared with the browser canvas.

    Serving it from the same JSON the Python renderers read keeps the GUI and web composites in
    step."""
    return load_art_layout()


@router.get("/card-types")
@limiter.limit(_READ_RATE_LIMIT)
async def list_card_types(request: Request):
    """List all card types (Personality, Holding, Event, etc.)."""
    try:
        types = await to_thread(query_all_types)
        return {"card_types": types, "count": len(types)}
    except Exception as e:
        logger.error(f"Error listing card types: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve card types")


@router.get("/card-types-by-deck")
@limiter.limit(_READ_RATE_LIMIT)
async def list_card_types_by_deck(
    request: Request,
    deck: Annotated[
        str, Query(description="Deck type to filter card types by (e.g. DYNASTY, FATE)")
    ],
):
    """List card types available for a specific deck type."""
    deck_title = deck.title()
    if deck_title not in _VALID_DECKS:
        raise HTTPException(status_code=422, detail=f"Unknown deck type: {deck}")
    try:
        types = await to_thread(query_types_by_deck, [deck_title])
        return {"card_types": types, "deck": deck_title, "count": len(types)}
    except Exception as e:
        logger.error(f"Error listing card types by deck: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve card types")


@router.get("/cards/random/{count}")
@limiter.limit(_READ_RATE_LIMIT)
async def random_cards(
    request: Request,
    count: Annotated[int, Path(ge=1, le=50, description="Number of random cards to return")],
    deck: Annotated[str | None, Query(description="Limit random cards to specific deck")] = None,
):
    """
    Get random cards from the database.

    Useful for testing, demo purposes, or generating sample hands.
    """
    try:
        selected = await to_thread(query_random_cards, count, deck)

        return {
            "cards": selected,
            "count": len(selected),
            "requested": count,
        }

    except Exception as e:
        logger.error(f"Error getting random cards: {e}")
        raise HTTPException(status_code=500, detail="Failed to retrieve random cards")
