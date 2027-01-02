import os
import re
from contextlib import contextmanager
from collections.abc import Generator, Sequence
from functools import cache
from typing import get_args

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

import logging

from yasuki_core.card_identity import card_slug, current_id
from yasuki_core.formats import Format
from yasuki_core.game_pieces.constants import RULEBOOK_PROXY_IDS
from yasuki_core.search.compile_sql import build_card_filter, escape_like
from yasuki_core.search.query import SearchQuery, Stat
from yasuki_core.search.vocabulary import (
    ALL_CLANS_MARKER,
    CLAN_CANONICAL,
    Vocabulary,
    clan_groups,
    rarity_names,
)

logger = logging.getLogger(__name__)

_pool: ConnectionPool | None = None

_PRIVATE_HOST_RE = re.compile(
    r"^("
    r"localhost|"
    r"127\.0\.0\.1|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"[a-zA-Z][a-zA-Z0-9_-]*"  # bare hostnames (e.g. Docker service names like 'db')
    r")$"
)


def _extract_host(dsn: str) -> str:
    """Extract the hostname from a PostgreSQL DSN."""
    after_scheme = dsn.split("://", 1)[-1]
    authority = after_scheme.split("/", 1)[0].split("?", 1)[0]
    host_port = authority.rsplit("@", 1)[-1]
    host = host_port.split(":")[0]
    return host


def _is_private_dsn(dsn: str) -> bool:
    """
    Detect whether a DSN points at a private or local host.

    Returns True for localhost, loopback, RFC-1918 addresses, and bare
    hostnames (single-label, no dots) such as Docker Compose service names.
    """
    return bool(_PRIVATE_HOST_RE.match(_extract_host(dsn)))


def mask_dsn(dsn: str) -> str:
    """Replace the password portion of a DSN with ``****`` for safe logging."""
    return re.sub(r"(://[^:]+:)[^@]+(@)", r"\1****\2", dsn)


def apply_sslmode(dsn: str) -> str:
    """Append an ``sslmode`` to a DSN aimed at a public host, leaving private/loopback hosts alone.

    Verify the server certificate and hostname (``sslmode=verify-full``) with the CA bundle when
    ``YASUKI_DB_SSL_ROOT_CERT`` points at one. Otherwise require encryption without authentication
    (``sslmode=require``). A DSN that already sets ``sslmode``, or that targets a private/loopback
    host, is returned unchanged.

    Parameters
    ----------
    dsn : str
        The PostgreSQL connection string to augment.

    Returns
    -------
    dsn : str
        The connection string, with an ``sslmode`` appended when warranted.
    """
    if "sslmode" in dsn or _is_private_dsn(dsn):
        return dsn
    separator = "&" if "?" in dsn else "?"
    root_cert = os.environ.get("YASUKI_DB_SSL_ROOT_CERT")
    if root_cert:
        return f"{dsn}{separator}sslmode=verify-full&sslrootcert={root_cert}"
    return f"{dsn}{separator}sslmode=require"


def get_connection_string() -> str:
    """
    Get PostgreSQL connection string from environment or use default.

    Checks YASUKI_DATABASE_URL first, then DATABASE_URL (used by Railway and
    other PaaS providers), then falls back to localhost. Public hosts get an ``sslmode`` appended
    (see ``apply_sslmode``).

    Returns
    -------
    dsn : str
        PostgreSQL connection string
    """
    dsn = os.environ.get(
        "YASUKI_DATABASE_URL", os.environ.get("DATABASE_URL", "postgresql://localhost/yasuki")
    )
    return apply_sslmode(dsn)


def init_pool(min_size: int = 2, max_size: int = 20) -> None:
    """
    Initialize the module-level connection pool.

    Safe to call multiple times, since subsequent calls are no-ops if the pool
    is already open.

    Parameters
    ----------
    min_size : int
        Minimum number of idle connections kept in the pool
    max_size : int
        Maximum number of connections the pool will open
    """
    global _pool
    if _pool is not None:
        return
    _pool = ConnectionPool(
        conninfo=get_connection_string(),
        min_size=min_size,
        max_size=max_size,
        open=True,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            # 30s rather than the accounts pool's 15s: the card reads include whole-corpus
            # queries over 20k prints, which pass that ceiling on a loaded machine.
            "options": "-c statement_timeout=30000",
            "connect_timeout": 5,
        },
    )
    logger.info("Database connection pool initialized (min=%d, max=%d)", min_size, max_size)


def close_pool() -> None:
    """Close the connection pool and release all connections."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
        logger.info("Database connection pool closed")


@contextmanager
def get_db_connection() -> Generator[psycopg.Connection, None, None]:
    """
    Context manager for database connections from the pool.

    Initializes the pool on first use if it has not been opened yet.

    Yields
    ------
    conn : psycopg.Connection
        Database connection with autocommit enabled and dict_row factory
    """
    if _pool is None:
        init_pool()
    with _pool.connection() as conn:
        yield conn


# Shared card columns: card-level fields plus multi-valued clan/type/deck/keyword text arrays.
_CARD_COLUMNS = """
    SELECT
        c.card_id,
        c.name,
        c.extended_title,
        (SELECT array_agg(deck::text ORDER BY deck) FROM card_decks d WHERE d.card_id = c.card_id)
            AS decks,
        (SELECT array_agg(type::text ORDER BY type) FROM card_card_types t WHERE t.card_id = c.card_id)
            AS types,
        (SELECT array_agg(clan ORDER BY clan) FROM card_clans cl WHERE cl.card_id = c.card_id)
            AS clans,
        -- The type line shows what the card prints. A keyword inherited from one of its abilities
        -- is searchable but not printed, so it is not rendered here.
        (SELECT array_agg(keyword ORDER BY keyword) FROM card_keywords k
            WHERE k.card_id = c.card_id AND k.printed)
            AS keywords,
        (SELECT array_agg(counter_key ORDER BY counter_key) FROM card_grants_counter g
            WHERE g.creator_card_id = c.card_id)
            AS grants,
        c.rules_text AS text,
        c.story,
        c.gold_cost, c.focus, c.force, c.chi,
        c.honor_requirement, c.personal_honor, c.gold_production,
        c.province_strength, c.starting_honor, c.back_card_id,
        c.is_unique, c.is_proxy, c.is_banned, c.extra,
        img.image_path, img.default_print_id, img.default_set_slug
    FROM cards c"""

# Joins each card to its back face so cross-face search predicates can reach the back's columns. The
# COUNT queries must carry the same join as the data select, or a `back.<col>` predicate 500s.
_CROSS_FACE_JOIN = "LEFT JOIN cards back ON back.card_id = c.back_card_id"


def _card_select(active_format: str | None = None) -> tuple[str, list]:
    """
    Build the shared card SELECT and its leading parameters.

    The default print (the one supplying ``image_path`` / ``default_print_id``) is the card's
    representative printing. With an active arc/format filter, it is the earliest printing from that
    format's arc. For a card carried into the format by rotation with no printing in that arc, it is
    the most recent printing whose own arc was already legal as of the format. Without a filter, or
    for a format with no era (Legacy/Modern), it is the earliest printing by release date.
    ``print_id`` is the final stable tiebreaker.

    Parameters
    ----------
    active_format : str, optional
        Name of the format whose arc and era the default print should reflect. When omitted, the
        default print is chosen by release date alone.

    Returns
    -------
    sql : str
        The SELECT up to and including the lateral image join, ready to append a WHERE clause to.
    select_params : list
        Positional parameters for the format-resolution join, to be prepended to the WHERE-clause
        params.
    """
    if active_format:
        # Resolve the active format once so the print ordering below can reference its arc and era.
        format_join = (
            "\n    LEFT JOIN LATERAL (SELECT f.arc, f.legal_from FROM formats f"
            " WHERE f.name = %s) af ON true"
        )
        # Keys: in-arc first; earliest in-arc / newest in-era otherwise; future-arc prints last.
        order_clause = (
            "ORDER BY (s.arc IS DISTINCT FROM af.arc),"
            " CASE WHEN s.arc IS NOT DISTINCT FROM af.arc OR af.legal_from IS NULL"
            " THEN s.release_date END ASC NULLS LAST,"
            " (COALESCE((SELECT min(f2.legal_from) FROM formats f2 WHERE f2.arc = s.arc),"
            " '-infinity'::date) > af.legal_from),"
            " s.release_date DESC NULLS LAST, p.print_id, pi.image_index"
        )
        select_params = [active_format]
    else:
        format_join = ""
        order_clause = "ORDER BY s.release_date NULLS LAST, p.print_id, pi.image_index"
        select_params = []

    sql = f"""{_CARD_COLUMNS}{format_join}
    LEFT JOIN LATERAL (
        SELECT pi.path AS image_path, p.print_id AS default_print_id, s.set_slug AS default_set_slug
        FROM prints p
        JOIN print_images pi ON pi.print_id = p.print_id AND pi.role = 'front'
        LEFT JOIN l5r_sets s ON s.set_id = p.set_id
        WHERE p.card_id = c.card_id
        {order_clause}
        LIMIT 1
    ) img ON true
    {_CROSS_FACE_JOIN}"""
    return sql, select_params


def query_all_cards() -> list[dict]:
    """Fetch every card with its multi-valued attributes and front image, ordered by name."""
    select_sql, _ = _card_select()
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(f"{select_sql} WHERE NOT c.is_back ORDER BY {_NAME_TIEBREAK}")
        return cur.fetchall()


def search_cards(query: str = "", deck_filter: str | None = None) -> list[dict]:
    """
    Search for cards by name or text.

    Parameters
    ----------
    query : str
        Search query (searches name and rules text)
    deck_filter : str, optional
        Filter by deck type ('FATE' or 'DYNASTY')

    Returns
    -------
    cards : list of dict
        Matching card records
    """
    conditions = []
    params = []

    if query:
        conditions.append("(c.name ILIKE %s ESCAPE '\\' OR c.rules_text ILIKE %s ESCAPE '\\')")
        search_pattern = f"%{escape_like(query)}%"
        params.extend([search_pattern, search_pattern])

    if deck_filter:
        conditions.append(
            "EXISTS (SELECT 1 FROM card_decks d WHERE d.card_id = c.card_id AND d.deck = %s::deck_type)"
        )
        params.append(deck_filter)

    where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""

    select_sql, _ = _card_select()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(f"{select_sql} {where_clause} ORDER BY {_NAME_TIEBREAK}", params)
            return cur.fetchall()


def query_all_prints() -> list[dict]:
    """
    Fetch all card prints from database with their set information.

    Returns
    -------
    prints : list of dict
        List of print records with card data and set information.
        Each print represents a unique card+set combination.
    """
    logger.debug("Querying all prints from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    c.card_id,
                    c.name,
                    c.extended_title,
                    (SELECT array_agg(deck::text ORDER BY deck) FROM card_decks d
                       WHERE d.card_id = c.card_id) AS decks,
                    (SELECT array_agg(type::text ORDER BY type) FROM card_card_types t
                       WHERE t.card_id = c.card_id) AS types,
                    (SELECT array_agg(clan ORDER BY clan) FROM card_clans cl
                       WHERE cl.card_id = c.card_id) AS clans,
                    c.rules_text AS text,
                    c.gold_cost, c.focus, c.force, c.chi,
                    c.honor_requirement, c.personal_honor, c.gold_production,
                    c.province_strength, c.starting_honor, c.is_unique,
                    p.print_id,
                    s.set_name,
                    p.rarity,
                    p.artist,
                    pi.path AS image_path,
                    p.flavor_text
                FROM prints p
                JOIN cards c ON c.card_id = p.card_id
                JOIN l5r_sets s ON s.set_id = p.set_id
                LEFT JOIN print_images pi
                    ON pi.print_id = p.print_id AND pi.role = 'front' AND pi.size = 'master'
                ORDER BY c.name, s.set_name
            """)
            results = cur.fetchall()
            logger.debug(f"Retrieved {len(results)} prints from database")
            return results


def get_card_by_id(card_id: str) -> dict | None:
    """
    Fetch a single card by ID.

    Parameters
    ----------
    card_id : str
        Card ID

    Returns
    -------
    card : dict or None
        Card record or None if not found
    """
    select_sql, _ = _card_select()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(f"{select_sql} WHERE c.card_id = %s", (card_id,))
            return cur.fetchone()


def get_prints_by_card_id(card_id: str) -> list[dict]:
    """
    Fetch all prints for a specific card.

    Parameters
    ----------
    card_id : str
        Card ID

    Returns
    -------
    prints : list of dict
        All prints of this card with set and image information
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    p.print_id, p.card_id, s.set_name, s.set_slug, p.rarity, p.artist,
                    front.path AS image_path,
                    COALESCE(back.path, pback.path) AS back_image_path,
                    p.flavor_text, p.rules_text,
                    COALESCE(bp.flavor_text, p.back_flavor) AS back_flavor_text,
                    p.back_title
                FROM prints p
                JOIN l5r_sets s ON s.set_id = p.set_id
                JOIN cards c ON c.card_id = p.card_id
                LEFT JOIN print_images front
                    ON front.print_id = p.print_id AND front.role = 'front' AND front.size = 'master'
                -- A flip card's back image/flavor live on the back card's matching printing; a
                -- printing's own special back (scroll / clan mon) is a role='back' image on it.
                LEFT JOIN prints bp ON bp.card_id = c.back_card_id AND bp.printing_id = p.printing_id
                LEFT JOIN print_images back
                    ON back.print_id = bp.print_id AND back.role = 'front' AND back.size = 'master'
                LEFT JOIN print_images pback
                    ON pback.print_id = p.print_id AND pback.role = 'back' AND pback.size = 'master'
                WHERE p.card_id = %s
                ORDER BY s.release_date NULLS LAST, p.print_id
            """,
                (card_id,),
            )
            return cur.fetchall()


def get_card_revisions(card_id: str) -> list[dict]:
    """
    Fetch a card's rules-text revision history, oldest first.

    Only errata'd cards have rows. An unerrata'd card returns an empty list. Revision 0 is
    the original printing text and the highest index is the current version (also mirrored
    onto the cards row). This backs the card page's errata badge and "what did it used to say"
    history.

    Parameters
    ----------
    card_id : str
        Card ID.

    Returns
    -------
    revisions : list of dict
        Revisions ordered by revision_index, each with its effective_date, source, rules_text,
        stats, keywords, image_path, and notes.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.revision_index, r.effective_date, d.title AS source, d.url AS source_url,
                       r.rules_text, r.stats, r.keywords, r.image_path, r.notes
                FROM card_revisions r
                LEFT JOIN documents d USING (document_id)
                WHERE r.card_id = %s
                ORDER BY r.revision_index
                """,
                (card_id,),
            )
            return cur.fetchall()


def get_cards_by_names(names: list[str], *, card_format: Format | None = None) -> list[dict]:
    """
    Fetch the cards a list of decklist names could resolve to, including their prints.

    Matches each name's slug, and the successor of a retired id, against card ids and the slugs of
    extended titles, the keys :func:`~yasuki_core.card_identity.resolve_name` resolves through.

    Parameters
    ----------
    names : list of str
        Card names to look up
    card_format : :class:`~yasuki_core.formats.Format`, optional
        The legality format to read each card as. A card with a state in that format carries the
        state's ``text`` and stats, and the ``keywords``, ``clans``, ``is_unique`` and ``extra`` of
        the printing the state selects. A card with no state in the format, and every card when
        omitted, carries its ``cards`` row.

    Returns
    -------
    cards : list of dict
        Matched card records, each with a ``prints`` key containing
        a list of print dicts (print_id, set_name, image_path, flavor_text)
    """
    if not names:
        return []
    slugs = [card_slug(name) for name in names]
    slugs += [successor for slug in slugs if (successor := current_id(slug)) not in (None, slug)]
    select_sql, _ = _card_select()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"{select_sql} "
                "WHERE (c.card_id = ANY(%s) OR c.slug = ANY(%s)) "
                "AND NOT c.is_back "
                "ORDER BY split_part(c.name, ',', 1) ASC, c.experience ASC, c.extended_title ASC",
                (slugs, slugs),
            )
            cards = cur.fetchall()
            _read_as_format(cur, cards, card_format)
            _attach_prints(cur, cards)
            return cards


def get_hashed_images() -> list[dict]:
    """
    Read every card image that carries perceptual hashes, for :mod:`yasuki_core.image_match`.

    Returns
    -------
    images : list of dict
        One record per front or back image, ordered by ``print_id``: ``print_id``, ``role``,
        ``image_path``, ``card_id``, ``set_name``, the card's ``types``, and ``dhash`` and
        ``art_dhash`` as 64 hex digits each.
    """
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                pi.print_id, pi.role, pi.path AS image_path, p.card_id, s.set_name,
                -- bit_send prefixes the bits with a 4-byte length.
                substr(encode(bit_send(pi.dhash), 'hex'), 9) AS dhash,
                substr(encode(bit_send(pi.art_dhash), 'hex'), 9) AS art_dhash,
                (SELECT array_agg(type::text ORDER BY type) FROM card_card_types t
                    WHERE t.card_id = p.card_id) AS types
            FROM print_images pi
            JOIN prints p ON p.print_id = pi.print_id
            JOIN l5r_sets s ON s.set_id = p.set_id
            WHERE pi.role IN ('front', 'back') AND pi.size = 'master'
                AND pi.dhash IS NOT NULL AND pi.art_dhash IS NOT NULL
            ORDER BY pi.print_id, pi.image_index
            """
        )
        return cur.fetchall()


def get_printings(print_ids: list[int]) -> dict[int, dict]:
    """
    Read the printings with the given ids.

    Returns
    -------
    printings : dict
        Maps each ``print_id`` found to its ``print_id`` and ``set_name`` and its card's
        ``card_id``, ``name``, ``extended_title``, ``decks``, ``types`` and ``is_back``.
    """
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                p.print_id, s.set_name, c.card_id, c.name, c.extended_title, c.is_back,
                (SELECT array_agg(deck::text ORDER BY deck) FROM card_decks d
                    WHERE d.card_id = c.card_id) AS decks,
                (SELECT array_agg(type::text ORDER BY type) FROM card_card_types t
                    WHERE t.card_id = c.card_id) AS types
            FROM prints p
            JOIN l5r_sets s ON s.set_id = p.set_id
            JOIN cards c ON c.card_id = p.card_id
            WHERE p.print_id = ANY(%s)
            """,
            (print_ids,),
        )
        return {row["print_id"]: row for row in cur.fetchall()}


def back_face_ids(records: list[dict]) -> list[str]:
    """The back-face ids the double-faced cards among ``records`` link to, for
    :func:`get_back_faces`."""
    return [record["back_card_id"] for record in records if record.get("back_card_id")]


def get_back_faces(card_ids: list[str]) -> list[dict]:
    """
    Fetch the back-face records named by ``card_ids``, including their prints.

    The companion to :func:`get_cards_by_names` for building a double-faced card: that query
    refuses back rows because a back is never deck-legal, and this one returns nothing else, so a
    caller resolving a decklist fetches the fronts by name and then their backs by the
    ``back_card_id`` each front carries.

    Parameters
    ----------
    card_ids : list of str
        Back-face card ids, as the fronts' ``back_card_id`` names them.

    Returns
    -------
    cards : list of dict
        The back records among ``card_ids``, each with a ``prints`` key as
        :func:`get_cards_by_names` shapes it.
    """
    if not card_ids:
        return []
    select_sql, _ = _card_select()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(f"{select_sql} WHERE c.card_id = ANY(%s) AND c.is_back", (card_ids,))
            cards = cur.fetchall()
            _attach_prints(cur, cards)
            return cards


def _read_as_format(cur, cards: list[dict], card_format: Format | None) -> None:
    """Give each of ``cards`` that has a state in ``card_format`` that state's text and stats, and
    the keywords, clans, uniqueness and ``extra`` of the printing the state selects."""
    if not cards or card_format is None:
        return
    cur.execute(
        """
        SELECT cs.card_id, cs.rules_text AS text,
            cs.gold_cost, cs.focus, cs.force, cs.chi,
            cs.honor_requirement, cs.personal_honor, cs.gold_production,
            cs.province_strength, cs.starting_honor,
            (SELECT array_agg(keyword ORDER BY keyword) FROM print_keywords k
                WHERE k.print_id = p.print_id)
                AS keywords,
            (SELECT array_agg(clan ORDER BY clan) FROM print_clans cl
                WHERE cl.print_id = p.print_id)
                AS clans,
            p.is_unique, p.extra
        FROM card_states cs
        JOIN prints p ON p.card_id = cs.card_id AND p.printing_id = cs.printing_id
        WHERE cs.format_name = %s AND cs.card_id = ANY(%s)
        """,
        (card_format, [card["card_id"] for card in cards]),
    )
    states = {row.pop("card_id"): row for row in cur.fetchall()}
    for card in cards:
        card.update(states.get(card["card_id"], {}))


def _attach_prints(cur, cards: list[dict]) -> None:
    """Give each of ``cards`` its ``prints`` list, in release order, with the back art each printing
    shows: the back face's own printing when the card has one, else the printing's own back image."""
    if not cards:
        return
    cur.execute(
        """
        SELECT p.print_id, p.card_id, s.set_name, pi.path AS image_path,
            COALESCE(back.path, pback.path) AS back_image_path, p.flavor_text
        FROM prints p
        JOIN l5r_sets s ON s.set_id = p.set_id
        JOIN cards c ON c.card_id = p.card_id
        LEFT JOIN print_images pi
            ON pi.print_id = p.print_id AND pi.role = 'front' AND pi.size = 'master'
        LEFT JOIN prints bp ON bp.card_id = c.back_card_id AND bp.printing_id = p.printing_id
        LEFT JOIN print_images back
            ON back.print_id = bp.print_id AND back.role = 'front' AND back.size = 'master'
        LEFT JOIN print_images pback
            ON pback.print_id = p.print_id AND pback.role = 'back' AND pback.size = 'master'
        WHERE p.card_id = ANY(%s)
        ORDER BY s.release_date NULLS LAST, p.print_id
        """,
        ([card["card_id"] for card in cards],),
    )
    prints_by_card: dict[str, list] = {}
    for row in cur.fetchall():
        prints_by_card.setdefault(row["card_id"], []).append(row)
    for card in cards:
        card["prints"] = prints_by_card.get(card["card_id"], [])


def all_card_ids() -> set[str]:
    """Every card id in the card database: the valid-id universe for deck-storage integrity checks.

    Returns
    -------
    card_ids : set of str
        All ids in ``cards``, including back faces, so any id that genuinely exists counts as known.
    """
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT card_id FROM cards")
        return {row["card_id"] for row in cur.fetchall()}


def card_display_names(card_ids: set[str]) -> dict[str, str]:
    """Map each card id to its display name (extended title, else name).

    Used to re-label art-swap donors when rendering a stored deck back to YAML, since deck_cards
    keeps a donor's id but not its name.

    Parameters
    ----------
    card_ids : set of str
        The ids to resolve. An empty set yields an empty map without touching the database.

    Returns
    -------
    names : dict mapping str to str
        Card id to display name, omitting any id absent from the card database.
    """
    if not card_ids:
        return {}
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT card_id, COALESCE(extended_title, name) AS display "
            "FROM cards WHERE card_id = ANY(%s)",
            (list(card_ids),),
        )
        return {row["card_id"]: row["display"] for row in cur.fetchall()}


def get_rulebook_proxies() -> dict[str, dict]:
    """The full record of every rulebook proxy, keyed by card id.

    Returns
    -------
    proxies : dict mapping str to dict
        Each rulebook proxy card id to its full card record, in the shape ``get_card_by_id``
        returns, omitting any id absent from the card database.
    """
    select_sql, _ = _card_select()
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(f"{select_sql} WHERE c.card_id = ANY(%s)", (list(RULEBOOK_PROXY_IDS),))
        return {record["card_id"]: record for record in cur.fetchall()}


def get_creates_for_cards(
    card_ids: list[str],
) -> tuple[dict[str, list[str]], dict[str, dict]]:
    """Resolve the tokens the given creator cards can create, plus each token's full record.

    Reads the ``card_creates`` relation for every id in ``card_ids`` and fetches each distinct
    token card with the same shape ``get_card_by_id`` returns, so the card factory can build a
    live token from it. Used once at deck load to populate ``TableState.creatable_tokens``.
    ``card_creates`` holds only spawnable cards. Counter/marker provenance lives in
    ``card_grants_counter``, so no marker filtering is needed here.

    Parameters
    ----------
    card_ids : list of str
        Creator card ids to look up creations for.

    Returns
    -------
    creates : dict mapping str to list of str
        Each creator card id to the token card ids it creates.
    tokens : dict mapping str to dict
        Each created token card id to its full card record.
    """
    if not card_ids:
        return {}, {}
    select_sql, _ = _card_select()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # Only the given (deck) card ids are queried, so a token that itself creates a token is
            # resolved one level deep. No such data exists today.
            cur.execute(
                "SELECT creator_card_id, created_card_id FROM card_creates "
                "WHERE creator_card_id = ANY(%s)",
                (card_ids,),
            )
            creates: dict[str, list[str]] = {}
            for row in cur.fetchall():
                creates.setdefault(row["creator_card_id"], []).append(row["created_card_id"])
            token_ids = sorted({tid for ids in creates.values() for tid in ids})
            tokens: dict[str, dict] = {}
            if token_ids:
                cur.execute(f"{select_sql} WHERE c.card_id = ANY(%s)", (token_ids,))
                for record in cur.fetchall():
                    tokens[record["card_id"]] = record
            return creates, tokens


def query_all_formats() -> list[str]:
    """
    Fetch all format names from database.

    Returns
    -------
    formats : list of str
        List of format names
    """
    logger.debug("Querying all formats from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT name FROM formats ORDER BY name")
            results = [row["name"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} formats from database")
            return results


def query_formats_ordered() -> list[dict]:
    """Fetch formats with their chronological ``legal_from``, arcs oldest-first then non-arc
    formats.

    Returns
    -------
    formats : list of dict
        Each row has ``name`` and ``legal_from`` (None for formats outside the storyline timeline,
        which sort last).
    """
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, legal_from FROM formats ORDER BY legal_from NULLS LAST, name")
        return cur.fetchall()


def query_cards_by_legality(format_name: str) -> list[str]:
    """
    Fetch the ids of cards legal in a format.

    Parameters
    ----------
    format_name : str
        Format name to filter by.

    Returns
    -------
    card_ids : list of str
        Ids of cards legal in the format.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT card_id FROM card_legalities WHERE format_name = %s ORDER BY card_id",
                (format_name,),
            )
            return [row["card_id"] for row in cur.fetchall()]


def query_all_sets() -> list[str]:
    """
    Fetch all unique set names from the prints table.

    Returns
    -------
    sets : list of str
        List of unique set names, sorted alphabetically
    """
    logger.debug("Querying all sets from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT s.set_name
                FROM l5r_sets s
                JOIN prints p ON p.set_id = s.set_id
                ORDER BY s.set_name
            """)
            results = [row["set_name"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} sets from database")
            return results


def query_all_decks() -> list[str]:
    """
    Fetch all unique deck types from cards.

    Returns
    -------
    decks : list of str
        List of deck types (e.g., FATE, DYNASTY)
    """
    logger.debug("Querying all deck types from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT deck::text AS deck FROM card_decks ORDER BY deck")
            results = [row["deck"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} deck types from database")
            return results


def get_card_backs() -> dict[tuple[str, str], str]:
    """
    Fetch the generic card backs.

    Returns
    -------
    backs : dict mapping (deck, era) to str
        Image path for each ``(deck, era)`` back, where era is one of ``'old'``, ``'new'``,
        ``'token'``.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT deck::text AS deck, era, image_path FROM card_backs")
            return {(row["deck"], row["era"]): row["image_path"] for row in cur.fetchall()}


# Marker stored in card_clans for senseis any clan may lead; not a selectable clan of its own.


def query_all_clans() -> list[str]:
    """
    Fetch all unique clans.

    Returns
    -------
    clans : list of str
        Clan names, sorted alphabetically.
    """
    logger.debug("Querying all clans from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT clan FROM card_clans ORDER BY clan")
            results = [row["clan"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} clans from database")
            return results


def query_clans_filtered(query: SearchQuery | None = None) -> list[str]:
    """
    Fetch the distinct clans among cards matching a query.

    Powers the deck builder's clan dropdown. The universal "All Clans" marker is excluded, leaving
    the selectable clans that have a matching card.

    Parameters
    ----------
    query : SearchQuery, optional
        The cards to collect clans from. A query naming a clan narrows the list to that clan, so
        the dropdown's own selection belongs outside it. Default every deck card.

    Returns
    -------
    clans : list of str
        Clan names with at least one matching card, sorted alphabetically.
    """
    where_clause, params = build_card_filter(query)
    sql = (
        f"SELECT DISTINCT cc.clan FROM cards c {_CROSS_FACE_JOIN}"
        f" JOIN card_clans cc ON cc.card_id = c.card_id {where_clause}"
    )
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            marker = ALL_CLANS_MARKER.lower()
            results = sorted(
                {
                    CLAN_CANONICAL.get(row["clan"].lower(), row["clan"])
                    for row in cur.fetchall()
                    if row["clan"].lower() != marker
                }
            )
            logger.debug(f"Retrieved {len(results)} filtered clans from database")
            return results


def query_all_types() -> list[str]:
    """
    Fetch all unique card types from cards.

    Returns
    -------
    types : list of str
        List of card types (e.g., Personality, Holding, Event)
    """
    logger.debug("Querying all card types from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT type::text AS type FROM card_card_types ORDER BY type")
            results = [row["type"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} card types from database")
            return results


def query_all_rarities() -> list[str]:
    """
    Fetch all unique rarities from prints.

    Returns
    -------
    rarities : list of str
        List of rarity values, sorted alphabetically
    """
    logger.debug("Querying all rarities from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT rarity
                FROM prints
                WHERE rarity IS NOT NULL AND rarity != ''
                ORDER BY rarity
            """)
            results = [row["rarity"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} rarities from database")
            return results


def query_types_by_deck(deck_types: list[str]) -> list[str]:
    """
    Fetch card types filtered by deck type(s).

    Parameters
    ----------
    deck_types : list of str
        List of deck types to filter by (e.g., ['FATE', 'DYNASTY'])

    Returns
    -------
    types : list of str
        List of card types for the specified deck(s), sorted alphabetically
    """
    logger.debug(f"Querying card types for decks: {deck_types}")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT t.type::text AS type
                FROM card_card_types t
                WHERE EXISTS (
                    SELECT 1 FROM card_decks d
                    WHERE d.card_id = t.card_id AND d.deck = ANY(%s::deck_type[])
                )
                ORDER BY type
            """,
                (deck_types,),
            )
            results = [row["type"] for row in cur.fetchall()]
            logger.debug(f"Retrieved {len(results)} card types for decks {deck_types}")
            return results


def query_stat_ranges() -> dict[str, tuple[int, int]]:
    """
    Fetch min and max values for all numeric card statistics.

    Returns
    -------
    ranges : dict of str to tuple of int
        Dictionary mapping stat field name to (min, max) tuple
    """
    logger.debug("Querying statistic ranges from database")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    MIN(force) as force_min, MAX(force) as force_max,
                    MIN(chi) as chi_min, MAX(chi) as chi_max,
                    MIN(honor_requirement) as honor_req_min, MAX(honor_requirement) as honor_req_max,
                    MIN(gold_cost) as gold_cost_min, MAX(gold_cost) as gold_cost_max,
                    MIN(personal_honor) as personal_honor_min, MAX(personal_honor) as personal_honor_max,
                    MIN(province_strength) as province_str_min, MAX(province_strength) as province_str_max,
                    MIN(gold_production) as gold_prod_min, MAX(gold_production) as gold_prod_max,
                    MIN(starting_honor) as starting_honor_min, MAX(starting_honor) as starting_honor_max,
                    MIN(focus) as focus_min, MAX(focus) as focus_max
                FROM cards
            """)
            row = cur.fetchone()

            ranges = {
                "force": (row["force_min"] or 0, row["force_max"] or 20),
                "chi": (row["chi_min"] or -2, row["chi_max"] or 15),
                "honor_requirement": (row["honor_req_min"] or 0, row["honor_req_max"] or 40),
                "gold_cost": (row["gold_cost_min"] or 0, row["gold_cost_max"] or 20),
                "personal_honor": (row["personal_honor_min"] or 0, row["personal_honor_max"] or 6),
                "province_strength": (row["province_str_min"] or -1, row["province_str_max"] or 20),
                "gold_production": (row["gold_prod_min"] or -1, row["gold_prod_max"] or 8),
                "starting_honor": (
                    row["starting_honor_min"] or -20,
                    row["starting_honor_max"] or 15,
                ),
                "focus": (row["focus_min"] or 0, row["focus_max"] or 5),
            }

            logger.debug(f"Retrieved statistic ranges: {ranges}")
            return ranges


def query_types_with_stat(stat_name: str) -> tuple[list[str], list[str]]:
    """
    Find which card types and deck types have a specific statistic.

    Parameters
    ----------
    stat_name : str
        Database column name (e.g., 'force', 'gold_production', 'starting_honor')

    Returns
    -------
    types : list of str
        Card types that can have this statistic
    decks : list of str
        Deck types that can have this statistic
    """
    # Whitelist of valid stat column names to prevent SQL injection
    valid_stats = {
        "force",
        "chi",
        "honor_requirement",
        "gold_cost",
        "personal_honor",
        "province_strength",
        "gold_production",
        "starting_honor",
        "focus",
    }

    if stat_name not in valid_stats:
        raise ValueError(f"Invalid stat name: {stat_name}")

    logger.debug(f"Querying types with stat '{stat_name}'")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT DISTINCT t.type::text AS type
                FROM card_card_types t JOIN cards c ON c.card_id = t.card_id
                WHERE c.{stat_name} IS NOT NULL
                ORDER BY type
            """)
            types = [row["type"] for row in cur.fetchall()]

            cur.execute(f"""
                SELECT DISTINCT d.deck::text AS deck
                FROM card_decks d JOIN cards c ON c.card_id = d.card_id
                WHERE c.{stat_name} IS NOT NULL
                ORDER BY deck
            """)
            decks = [row["deck"] for row in cur.fetchall()]

            logger.debug(f"Stat '{stat_name}' found in types: {types}, decks: {decks}")
            return types, decks


def query_all_stat_type_mappings() -> dict[str, tuple[set[str], set[str]]]:
    """
    Query all stat-to-type/deck mappings in a single database call.

    Returns
    -------
    mappings : dict of str to tuple of set
        Maps stat name to (set of types, set of decks) that can have that stat
    """
    valid_stats = [
        "force",
        "chi",
        "honor_requirement",
        "gold_cost",
        "personal_honor",
        "province_strength",
        "gold_production",
        "starting_honor",
        "focus",
    ]

    logger.debug("Querying all stat-type mappings")
    mappings = {}

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for stat in valid_stats:
                # Single query per stat, but all done in one connection
                cur.execute(f"""
                    SELECT
                        (SELECT array_agg(DISTINCT t.type::text ORDER BY t.type::text)
                           FROM card_card_types t JOIN cards c ON c.card_id = t.card_id
                           WHERE c.{stat} IS NOT NULL) AS types,
                        (SELECT array_agg(DISTINCT d.deck::text ORDER BY d.deck::text)
                           FROM card_decks d JOIN cards c ON c.card_id = d.card_id
                           WHERE c.{stat} IS NOT NULL) AS decks
                """)
                row = cur.fetchone()
                types = set(row["types"]) if row["types"] else set()
                decks = set(row["decks"]) if row["decks"] else set()
                mappings[stat] = (types, decks)

    logger.debug(f"Retrieved mappings for {len(mappings)} stats")
    return mappings


def query_sets_by_format(format_name: str) -> list[str]:
    """
    Fetch the set names that belong to a format's arc/era.

    Arc-specific formats (e.g. "Clan Wars (Imperial)") return only sets from that arc, while
    cross-era formats (Modern, Legacy) return every set holding a card legal in the format.

    Parameters
    ----------
    format_name : str
        Format name to filter by.

    Returns
    -------
    sets : list of str
        Set names, sorted alphabetically.
    """
    logger.debug("Querying sets for format '%s'", format_name)

    cross_era_formats = {"Modern", "Legacy", "Not Legal (Proxy)", "Unreleased"}
    legal = "p.card_id IN (SELECT card_id FROM card_legalities WHERE format_name = %s)"
    arc_match = (
        "(s.arc ILIKE '%%' || SPLIT_PART(%s, ' (', 1) || '%%'"
        " OR %s ILIKE '%%' || s.arc || '%%'"
        " OR s.arc = SPLIT_PART(%s, ' (', 1))"
    )
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if format_name in cross_era_formats:
                cur.execute(
                    f"SELECT DISTINCT s.set_name FROM l5r_sets s JOIN prints p ON p.set_id = s.set_id"
                    f" WHERE {legal} ORDER BY s.set_name",
                    (format_name,),
                )
            else:
                cur.execute(
                    f"SELECT DISTINCT s.set_name FROM l5r_sets s JOIN prints p ON p.set_id = s.set_id"
                    f" WHERE {legal} AND {arc_match} ORDER BY s.set_name",
                    (format_name, format_name, format_name, format_name),
                )
            return [row["set_name"] for row in cur.fetchall()]


def query_cards_filtered(query: SearchQuery | None = None) -> list[dict]:
    """
    Query every card matching a search. For paginated access, use ``query_cards_page``.

    Parameters
    ----------
    query : SearchQuery, optional
        The search. Default every deck card.

    Returns
    -------
    cards : list of dict
        Card records matching the search, sorted by name.
    """
    where_clause, params = build_card_filter(query)
    select_sql, select_params = _card_select(query.active_format if query else None)
    sql = f"{select_sql} {where_clause} ORDER BY c.name"
    params = select_params + params

    logger.debug(f"Executing filtered query with {len(params)} params")
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            results = cur.fetchall()
            logger.debug(f"Retrieved {len(results)} cards from filtered query")
            return results


# Whitelist of sortable card columns. Keys are the public sort identifiers accepted by the API;
# values are the qualified SQL columns. Restricting ORDER BY to this map keeps the sort key
# injection-safe even though it is interpolated into the query string.
_SORT_COLUMNS = {
    "name": "c.name",
    "force": "c.force",
    "chi": "c.chi",
    "gold_cost": "c.gold_cost",
    "focus": "c.focus",
    "personal_honor": "c.personal_honor",
    "honor_requirement": "c.honor_requirement",
    "province_strength": "c.province_strength",
}


# An experience version can wear an epithet ("Bayushi Kachiko, Seven Thunder"), so sorting on the
# base name (before the first comma) keeps a character's versions together; experience then orders
# them (Inexperienced, base, Exp, Exp2, ...) and extended_title stabilises one level's set variants.
_NAME_SORT = "split_part(c.name, ',', 1)"
_NAME_TIEBREAK = f"{_NAME_SORT} ASC, c.experience ASC, c.extended_title ASC"


def _order_by_clause(sort: str, order: str) -> str:
    """Build a safe ``ORDER BY`` clause from a whitelisted sort key and direction.

    Numeric stats sort NULLs last (cards without the stat fall to the end in both directions).
    Every sort then tiebreaks by base name, experience level, and extended_title for a stable,
    intuitive order. An unknown key falls back to name.
    """
    column = _SORT_COLUMNS.get(sort, "c.name")
    direction = "DESC" if str(order).lower() == "desc" else "ASC"
    if column == "c.name":
        return f"ORDER BY {_NAME_SORT} {direction}, c.experience ASC, c.extended_title ASC"
    return f"ORDER BY {column} {direction} NULLS LAST, {_NAME_TIEBREAK}"


def query_cards_page(
    query: SearchQuery | None = None,
    *,
    limit: int = 100,
    offset: int = 0,
    sort: str = "name",
    order: str = "asc",
) -> tuple[list[dict], int]:
    """
    Query a single page of cards with SQL-level pagination.

    Runs a ``COUNT(*)`` query (without the lateral join) and a paginated
    data query in the same connection for consistency and efficiency.

    Parameters
    ----------
    query : SearchQuery, optional
        The search. Default every deck card.
    limit : int
        Maximum rows to return (default 100)
    offset : int
        Number of rows to skip (default 0)
    sort : str
        Column to order by, one of name, force, chi, gold_cost, focus, personal_honor,
        honor_requirement, or province_strength. An unknown value falls back to name.
        Default 'name'.
    order : str
        Sort direction, ``'asc'`` or ``'desc'``. Default 'asc'.

    Returns
    -------
    cards : list of dict
        One page of card records, ordered by the requested sort
    total : int
        Total number of cards matching the filters (for pagination metadata)
    """
    where_clause, params = build_card_filter(query)
    select_sql, select_params = _card_select(query.active_format if query else None)

    count_sql = f"SELECT COUNT(*) AS n FROM cards c {_CROSS_FACE_JOIN} {where_clause}"
    order_by = _order_by_clause(sort, order)
    # The page is cut from bare card ids first, so the per-card default-print join in the select
    # runs for the page alone, never for every match.
    page_ids = (
        f"SELECT c.card_id FROM cards c {_CROSS_FACE_JOIN} {where_clause} {order_by}"
        " LIMIT %s OFFSET %s"
    )
    data_sql = f"{select_sql} WHERE c.card_id IN ({page_ids}) {order_by}"
    data_params = select_params + params + [limit, offset]

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(count_sql, params)
            total = cur.fetchone()["n"]

            cur.execute(data_sql, data_params)
            cards = cur.fetchall()

    logger.debug(
        "Page query: %d cards returned, %d total (limit=%d, offset=%d)",
        len(cards),
        total,
        limit,
        offset,
    )
    return cards, total


def count_cards_filtered(query: SearchQuery | None = None) -> int:
    """
    Count the cards matching a search without fetching row data.

    Skips the lateral print join, making it significantly cheaper than
    ``query_cards_filtered`` when only the count is needed.

    Parameters
    ----------
    query : SearchQuery, optional
        The search. Default every deck card.

    Returns
    -------
    count : int
        Number of matching cards
    """
    where_clause, params = build_card_filter(query)
    sql = f"SELECT COUNT(*) AS n FROM cards c {_CROSS_FACE_JOIN} {where_clause}"

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()["n"]


# Stat columns are the Stat names, an allowlist, so interpolating them into SQL is safe.
_STATS_JSON = ", ".join(f"'{stat}', {{face}}.{stat}" for stat in get_args(Stat))


def query_search_records(card_ids: Sequence[str]) -> list[dict]:
    """
    Fetch what a search reads of each card, for a backend that evaluates a predicate in memory.

    Parameters
    ----------
    card_ids : sequence of str
        The cards to fetch. An id with no card is skipped.

    Returns
    -------
    records : list of dict
        One per card, keyed as follows. ``card_id``, ``name``, ``name_normalized``,
        ``extended_title``, ``rules_text`` and ``story`` are the card's own columns.
        ``back_rules_text`` is the back face's rules text, or None for a card with no back.
        ``stats`` and ``back_stats`` map each stat to the front and back face's value, and
        ``back_stats`` is None for a card with no back. ``is_unique``, ``is_banned``, ``is_flip``
        and ``has_errata`` are the ``is:`` flags. ``keywords`` (lowercased), ``clans``, ``types``
        and ``decks`` list the card's values. ``prints`` lists each printing's ``set``,
        ``release_date``, ``rarity``, ``artist``, ``flavor_text``, ``back_flavor`` and
        ``rules_text``. ``formats`` lists each format the card is legal in, with its ``name`` and
        ``legal_from``.
    """
    sql = f"""
        SELECT c.card_id, c.name, c.name_normalized, c.extended_title, c.rules_text, c.story,
            back.rules_text AS back_rules_text,
            json_build_object({_STATS_JSON.format(face="c")}) AS stats,
            CASE WHEN back.card_id IS NULL THEN NULL
                ELSE json_build_object({_STATS_JSON.format(face="back")}) END AS back_stats,
            COALESCE(c.is_unique, FALSE) AS is_unique,
            COALESCE(c.is_banned, FALSE) AS is_banned,
            c.back_card_id IS NOT NULL AS is_flip,
            c.errata_text IS NOT NULL AS has_errata,
            ARRAY(SELECT lower(keyword) FROM card_keywords k WHERE k.card_id = c.card_id)
                AS keywords,
            ARRAY(SELECT clan FROM card_clans cl WHERE cl.card_id = c.card_id) AS clans,
            ARRAY(SELECT type::text FROM card_card_types t WHERE t.card_id = c.card_id) AS types,
            ARRAY(SELECT deck::text FROM card_decks d WHERE d.card_id = c.card_id) AS decks,
            COALESCE((
                SELECT json_agg(json_build_object(
                    'set', s.set_name, 'release_date', s.release_date, 'rarity', p.rarity,
                    'artist', p.artist, 'flavor_text', p.flavor_text,
                    'back_flavor', p.back_flavor, 'rules_text', p.rules_text))
                FROM prints p LEFT JOIN l5r_sets s ON s.set_id = p.set_id
                WHERE p.card_id = c.card_id), '[]') AS prints,
            COALESCE((
                SELECT json_agg(json_build_object('name', f.name, 'legal_from', f.legal_from))
                FROM card_legalities cl JOIN formats f ON f.name = cl.format_name
                WHERE cl.card_id = c.card_id), '[]') AS formats
        FROM cards c {_CROSS_FACE_JOIN}
        WHERE c.card_id = ANY(%s)
        ORDER BY c.card_id
    """
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(sql, [list(card_ids)])
        return cur.fetchall()


@cache
def load_search_vocabulary() -> Vocabulary:
    """
    Read every name a search may use from the card database, once per process.

    A reseed of the card database reaches searches after the process restarts.

    Raises
    ------
    LookupError
        If the card database is not seeded, so that an empty vocabulary is never cached.
    """
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT unnest(enum_range(NULL::card_type))::text AS name")
            card_types = {row["name"].lower(): row["name"] for row in cur.fetchall()}
            cur.execute("SELECT unnest(enum_range(NULL::deck_type))::text AS name")
            decks = {row["name"].lower(): row["name"] for row in cur.fetchall()}
            cur.execute("SELECT DISTINCT clan FROM card_clans")
            clans = clan_groups(row["clan"] for row in cur.fetchall())
            cur.execute("SELECT DISTINCT lower(keyword) AS keyword FROM card_keywords")
            keywords = frozenset(row["keyword"] for row in cur.fetchall())
            cur.execute("SELECT DISTINCT rarity FROM prints WHERE rarity <> ''")
            rarities = rarity_names(row["rarity"] for row in cur.fetchall())
            cur.execute(
                "SELECT set_name, code, release_date FROM l5r_sets"
                " ORDER BY release_date NULLS LAST, set_name"
            )
            set_rows = cur.fetchall()
            cur.execute(
                "SELECT name, search_names, legal_from FROM formats"
                " ORDER BY legal_from NULLS LAST, name"
            )
            format_rows = cur.fetchall()
    if not set_rows or not keywords:
        raise LookupError("The card database has no sets or keywords. Run pixi run install-db.")

    sets: dict[str, tuple[str, ...]] = {}
    for row in set_rows:
        for key in {name.lower() for name in (row["set_name"], row["code"]) if name}:
            sets[key] = (*sets.get(key, ()), row["set_name"])
    formats: dict[str, tuple[str, ...]] = {}
    for row in format_rows:
        for name in row["search_names"] or (row["name"].lower(),):
            formats[name] = (*formats.get(name, ()), row["name"])
    return Vocabulary(
        card_types=card_types,
        decks=decks,
        clans=clans,
        keywords=keywords,
        rarities=rarities,
        sets=sets,
        set_release_dates={
            row["set_name"]: row["release_date"] for row in set_rows if row["release_date"]
        },
        formats=formats,
        format_legal_from={
            row["name"]: row["legal_from"] for row in format_rows if row["legal_from"]
        },
    )


def query_random_cards(
    count: int,
    deck_filter: str | None = None,
) -> list[dict]:
    """
    Fetch random cards using SQL-level sampling.

    Parameters
    ----------
    count : int
        Number of random cards to return
    deck_filter : str, optional
        Limit to a specific deck type (e.g. 'FATE', 'DYNASTY')

    Returns
    -------
    cards : list of dict
        Randomly selected card records
    """
    conditions: list[str] = ["NOT c.is_back"]
    params: list = []

    if deck_filter:
        conditions.append(
            "EXISTS (SELECT 1 FROM card_decks d WHERE d.card_id = c.card_id AND d.deck = %s::deck_type)"
        )
        params.append(deck_filter)

    where_clause = "WHERE " + " AND ".join(conditions)

    # Draw the random ids from the bare cards table, then build the full record (lateral image join
    # and per-card aggregate subqueries) for only those rows. Sorting the whole select by RANDOM()
    # computes every card's aggregates before discarding all but ``count`` of them. A full-table
    # scan times out at scale.
    select_sql, select_params = _card_select()
    picked = f"SELECT c.card_id FROM cards c {where_clause} ORDER BY RANDOM() LIMIT %s"
    sql = f"{select_sql} WHERE c.card_id IN ({picked}) ORDER BY RANDOM()"
    data_params = select_params + params + [count]

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, data_params)
            return cur.fetchall()
