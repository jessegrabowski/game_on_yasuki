import argparse
import datetime
import logging
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

from yasuki_core import DATABASE_DIR, card_identity
from yasuki_core.card_art import (
    Rect,
    art_hash_box,
    art_rect,
    era_for_date,
    layout_type,
    set_dates,
)
from yasuki_core.image_hash import dhash
from yasuki_core.install.card_index import (
    DEFAULT_CARDS_PATH,
    DEFAULT_SET_INFO_PATH,
    LOCAL_SET_SUFFIX,
)
from yasuki_core.install.sets_to_sql import read_sets
from yasuki_core.yaml_io import load_yaml, read_yaml

logger = logging.getLogger(__name__)

_SET_KEY = "set:"
_CARD_KEY = "- card_id: "
_FILE_KEY = "    file: "
_SHA_KEY = "    sha256: "
_HASH_KEYS = ("    dhash: ", "    art_dhash: ")


def image_hashes(path: Path, rect: Rect) -> tuple[str, str]:
    """An image's whole-card hash and the hash of its art window, cut by its layout's art rect."""
    with Image.open(path) as image:
        rgb = image.convert("RGB")
    art = rgb.crop(art_hash_box(rect, rgb.width, rgb.height))
    return dhash(np.asarray(rgb)), dhash(np.asarray(art))


def _scalar(text: str) -> str:
    """The string a YAML scalar holds. The manifest quotes some, such as the card id ``'on'``."""
    return str(load_yaml(text))


def _hash_line_slots(lines: list[str], *, rehash: bool) -> dict[int, tuple[str, str]]:
    """Map the index of each ``sha256`` line whose hashes are to be written to its (card id, image
    file): every one when ``rehash``, else those lacking a hash line after them."""
    slots = {}
    card_id = file_name = ""
    for index, line in enumerate(lines):
        if line.startswith(_CARD_KEY):
            card_id = _scalar(line[len(_CARD_KEY) :])
        elif line.startswith(_FILE_KEY):
            file_name = _scalar(line[len(_FILE_KEY) :])
        elif line.startswith(_SHA_KEY):
            following = lines[index + 1 : index + 1 + len(_HASH_KEYS)]
            hashed = all(any(text.startswith(key) for text in following) for key in _HASH_KEYS)
            if rehash or not hashed:
                slots[index] = (card_id, file_name)
    return slots


def write_manifest_hashes(
    manifest: Path,
    sets_dir: Path,
    art_rect_for: Callable[[str, str], Rect],
    executor: ProcessPoolExecutor,
    *,
    rehash: bool,
) -> int:
    """
    Write the ``dhash`` and ``art_dhash`` lines of a manifest's file entries.

    The manifest is edited as text, lines written after an entry's ``sha256``, so the rest of the
    file keeps its bytes. An entry whose image is absent from ``sets_dir`` is left as it is.

    Parameters
    ----------
    manifest : path
        A per-set image manifest, ``<set_slug>.yaml``.
    sets_dir : path
        The local image tree holding ``<set_slug>/<file>``.
    art_rect_for : callable
        Maps a card id and the manifest's set name to the art rect of that printing's layout.
    executor : :class:`~concurrent.futures.ProcessPoolExecutor`
        Pool the image decoding runs on.
    rehash : bool
        Whether to hash every entry again and correct the lines that no longer match the image or
        its art rect. If False, only entries lacking a hash line are hashed.

    Returns
    -------
    written : int
        Number of file entries whose hash lines were added or changed.
    """
    lines = manifest.read_text(encoding="utf-8").splitlines(keepends=True)
    set_name = load_yaml(next(line for line in lines if line.startswith(_SET_KEY)))["set"]
    slots = {
        index: (path, art_rect_for(card_id, set_name))
        for index, (card_id, file_name) in _hash_line_slots(lines, rehash=rehash).items()
        if (path := sets_dir / manifest.stem / file_name).is_file()
    }
    if not slots:
        return 0

    paths, rects = zip(*slots.values())
    hashes = executor.map(image_hashes, paths, rects, chunksize=64)
    written = 0
    for index, digests in sorted(zip(slots, hashes), reverse=True):
        present = lines[index + 1 : index + 1 + len(_HASH_KEYS)]
        stale = [line for line in present if line.startswith(_HASH_KEYS)]
        fresh = [f"{key}{digest}\n" for key, digest in zip(_HASH_KEYS, digests)]
        if stale != fresh:
            lines[index + 1 : index + 1 + len(stale)] = fresh
            written += 1

    if written:
        manifest.write_text("".join(lines), encoding="utf-8")
    return written


def card_types(cards_dir: Path) -> dict[str, list[str]]:
    """Each card id in the per-set YAML mapped to its card types, sorted. A card of two types takes
    its layout from the first, and :mod:`yasuki_core.image_match` reads them sorted too."""
    types: dict[str, list[str]] = {}
    for set_file in sorted(cards_dir.glob("*.yaml")):
        if set_file.name.endswith(LOCAL_SET_SUFFIX):
            continue
        for entry in read_yaml(set_file).get("cards", []):
            types.setdefault(card_identity.card_id(entry), sorted(entry.get("types") or []))
    return types


def layout_art_rect(
    card_types: dict[str, list[str]],
    dates: dict[str, datetime.date | None],
    card_id: str,
    set_name: str,
) -> Rect:
    """The art rect of a card's layout in a set. Raise KeyError for a card ``card_types`` lacks,
    whose layout is unknown."""
    return art_rect((era_for_date(dates.get(set_name)), layout_type(card_types[card_id])))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Write the perceptual hashes of card images into the image manifests."
    )
    parser.add_argument("sets_dir", type=Path, help="local image tree, <set_slug>/<file>")
    parser.add_argument(
        "--rehash",
        action="store_true",
        help="hash every image again, correcting hashes an image or art rect change left stale",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)

    sets = read_sets(DEFAULT_SET_INFO_PATH).values()
    dates = set_dates([(row.set_name, row.release_date, row.arc) for row in sets])
    art_rect_for = partial(layout_art_rect, card_types(DEFAULT_CARDS_PATH), dates)

    with ProcessPoolExecutor() as executor:
        for manifest in sorted((DATABASE_DIR / "images").glob("*.yaml")):
            written = write_manifest_hashes(
                manifest, args.sets_dir, art_rect_for, executor, rehash=args.rehash
            )
            if written:
                logger.info("%s: %d entries hashed", manifest.name, written)


if __name__ == "__main__":
    main()
