import datetime
import logging
import re
import sys
from pathlib import Path
from typing import NamedTuple

import psycopg

from yasuki_core.yaml_io import read_yaml

logger = logging.getLogger(__name__)


_ORDINAL = re.compile(r"(\d+)(?:st|nd|rd|th)", re.IGNORECASE)


def coerce_date(raw) -> datetime.date | None:
    """
    Parse a date, returning None for missing or unparseable values.

    Accepts ISO ``YYYY-MM-DD`` and long form like ``November 5th, 2012`` (ordinal suffix tolerated).
    """
    if raw is None:
        return None
    if isinstance(raw, datetime.date):
        return raw
    text = str(raw).strip()
    if not text or text == "-":
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.datetime.strptime(_ORDINAL.sub(r"\1", text), "%B %d, %Y").date()
    except ValueError:
        logger.warning("Unparseable date, storing NULL: %r", raw)
        return None


def coerce_int(raw) -> int | None:
    """Parse an integer, returning None when the value is missing or non-numeric."""
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def set_slug(name: str) -> str:
    """Filesystem/URL slug for a set name (lowercase alphanumerics joined by underscores)."""
    s = name.lower().replace("&", "and").replace("'", "")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


class SetRow(NamedTuple):
    set_name: str
    set_slug: str
    code: str | None
    arc: str
    release_date: datetime.date | None
    digital: bool
    featured_factions: str | None
    size_raw: int | None
    border: str | None
    notes: str | None


def read_sets(set_info_path: Path) -> dict[str, SetRow]:
    """
    Read the arc-grouped set_info YAML into one row per set name.

    A name that recurs across arcs (e.g. promotional cards) is kept once, from its first arc.

    Parameters
    ----------
    set_info_path : path
        Path to the arc-grouped set_info YAML.

    Returns
    -------
    sets : dict of str to SetRow
        The rows keyed by set name, in file order.
    """
    data = read_yaml(set_info_path)
    sets: dict[str, SetRow] = {}
    for arc in data["arcs"]:
        for entry in arc.get("sets") or []:
            name = entry["set_name"].strip()
            sets.setdefault(
                name,
                SetRow(
                    set_name=name,
                    set_slug=set_slug(name),
                    code=entry.get("code"),
                    arc=arc["name"],
                    release_date=coerce_date(entry.get("release_date")),
                    digital=bool(entry.get("digital", False)),
                    featured_factions=entry.get("featured_factions"),
                    size_raw=coerce_int(entry.get("size")),
                    border=entry.get("border"),
                    notes=entry.get("notes"),
                ),
            )
    return sets


def load_l5r_sets(sets: dict[str, SetRow], cur: psycopg.Cursor) -> None:
    """
    Upsert the set rows into l5r_sets.

    Parameters
    ----------
    sets : dict of str to SetRow
        The rows from :func:`read_sets`.
    cur : psycopg.Cursor
        Cursor inside the installer's transaction, which commits.
    """
    # Self-migrate so the loader populates the column on databases created before it was added.
    cur.execute("ALTER TABLE l5r_sets ADD COLUMN IF NOT EXISTS code TEXT")
    cur.executemany(
        """
        INSERT INTO l5r_sets
          (set_name, set_slug, code, arc, release_date, digital, featured_factions,
           size_raw, border, notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (set_name) DO UPDATE SET
          set_slug = EXCLUDED.set_slug, code = EXCLUDED.code, arc = EXCLUDED.arc,
          release_date = EXCLUDED.release_date, digital = EXCLUDED.digital,
          featured_factions = EXCLUDED.featured_factions, size_raw = EXCLUDED.size_raw,
          border = EXCLUDED.border, notes = EXCLUDED.notes
        """,
        list(sets.values()),
    )
    logger.info("Loaded %d sets", len(sets))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    with psycopg.connect(sys.argv[2]) as conn, conn.cursor() as cur:
        load_l5r_sets(read_sets(Path(sys.argv[1])), cur)
