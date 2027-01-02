from dataclasses import dataclass
from functools import cache

import numpy as np

from yasuki_core.card_art import Rect, art_rect, classify
from yasuki_core.database import get_hashed_images, get_printings
from yasuki_core.image_hash import HASH_BITS, row_mask


def _words(digests: list[str]) -> np.ndarray:
    """Hex digests as rows of big-endian 64-bit words, shape (len(digests), HASH_BITS / 64)."""
    packed = np.frombuffer(bytes.fromhex("".join(digests)), dtype=">u8")
    return packed.astype(np.uint64).reshape(len(digests), HASH_BITS // 64)


@dataclass(frozen=True)
class HashedImages:
    """
    The hashed card images, one row per image, ordered by ``print_id``.

    ``hashes`` and ``art_hashes`` hold each image's ``dhash`` and ``art_dhash`` as 64-bit words.
    ``art_rows`` selects, in the same layout, the hash rows inside the image's art window, and
    ``art_rects`` is that window. ``card_codes`` is equal for two images exactly when they show
    the same card, and ``is_back`` marks the back face of a double-faced printing.
    """

    print_ids: np.ndarray
    card_codes: np.ndarray
    is_back: np.ndarray
    image_paths: tuple[str, ...]
    hashes: np.ndarray
    art_hashes: np.ndarray
    art_rows: np.ndarray
    art_rects: tuple[Rect, ...]


def hashed_images(rows: list[dict]) -> HashedImages:
    """Build the table of hashed images from :func:`~yasuki_core.database.get_hashed_images`
    records."""
    art_rects = tuple(art_rect(classify(row, row["set_name"])) for row in rows)
    rows_of = {rect: row_mask(rect[1], rect[3]) for rect in set(art_rects)}
    card_codes = {card_id: code for code, card_id in enumerate({row["card_id"] for row in rows})}

    return HashedImages(
        print_ids=np.array([row["print_id"] for row in rows]),
        card_codes=np.array([card_codes[row["card_id"]] for row in rows]),
        is_back=np.array([row["role"] == "back" for row in rows]),
        image_paths=tuple(row["image_path"] for row in rows),
        hashes=_words([row["dhash"] for row in rows]),
        art_hashes=_words([row["art_dhash"] for row in rows]),
        art_rows=_words([rows_of[rect] for rect in art_rects]),
        art_rects=art_rects,
    )


@cache
def load_hashed_images() -> HashedImages:
    """
    Read the hashed card images from the card database, once per process.

    A reseed of the card database reaches image matching after the process restarts.

    Raises
    ------
    LookupError
        If no image carries hashes, so that an empty table is never cached.
    """
    rows = get_hashed_images()
    if not rows:
        raise LookupError("no card image carries perceptual hashes; rebuild the card database")
    return hashed_images(rows)


def _distances(hashes: np.ndarray, queries: np.ndarray, masks: np.ndarray) -> np.ndarray:
    """Bits each query differs in from each stored hash under the query's mask, shape
    (queries, hashes)."""
    differing = (hashes[None, :, :] ^ queries[:, None, :]) & masks[:, None, :]
    return np.bitwise_count(differing).sum(axis=2, dtype=np.int64)


def _runner_up(distances: np.ndarray, nearest: int, card_codes: np.ndarray) -> int | None:
    """The distance to the nearest image of any card other than the nearest image's."""
    others = distances[card_codes != card_codes[nearest]]
    return int(others.min()) if others.size else None


@dataclass(frozen=True)
class ImageMatch:
    """
    The stored images nearest one image hash, as row indices into a :class:`HashedImages`.

    ``image`` is nearest over the whole hash, at ``distance`` bits, and ``runner_up_distance`` is
    the distance to the nearest image of another card. ``frame`` is nearest over the rows outside
    its own art window, at ``frame_distance`` bits counted over those rows, and ``art_distance``
    is how far that same image is over the rows inside the window.
    """

    image: int
    distance: int
    runner_up_distance: int | None
    frame: int
    frame_distance: int
    art_distance: int


def nearest_images(images: HashedImages, digests: list[str]) -> list[ImageMatch]:
    """
    Find the stored image nearest each perceptual hash, whole and by its frame rows.

    One card's art in another card's frame hashes nearest the card whose art it carries, so each
    hash is also matched on the rows outside the art window alone. Which rows those are depends
    on the layout of the card the frame belongs to, which is not known in advance. The rows of the
    whole-image match's layout give a first frame, and the rows of that frame's layout give the
    frame returned.

    Images tied on distance resolve to the lowest row, and so to the lowest ``print_id``, except
    that the frame is the whole-image match whenever that is among the nearest.
    """
    queries = _words(digests)
    every_row = np.full_like(queries, np.iinfo(np.uint64).max)

    whole = _distances(images.hashes, queries, every_row)
    nearest = whole.argmin(axis=1)

    first_frame = _distances(images.hashes, queries, ~images.art_rows[nearest]).argmin(axis=1)
    by_frame = _distances(images.hashes, queries, ~images.art_rows[first_frame])
    frame = by_frame.argmin(axis=1)

    matches = []
    for i, (image, framed) in enumerate(zip(nearest.tolist(), frame.tolist())):
        if by_frame[i, image] == by_frame[i, framed]:
            framed = image
        over_art = (images.hashes[framed] ^ queries[i]) & images.art_rows[framed]
        matches.append(
            ImageMatch(
                image=image,
                distance=int(whole[i, image]),
                runner_up_distance=_runner_up(whole[i], image, images.card_codes),
                frame=framed,
                frame_distance=int(by_frame[i, framed]),
                art_distance=int(np.bitwise_count(over_art).sum()),
            )
        )
    return matches


@dataclass(frozen=True)
class ArtMatch:
    """The front image whose art window is nearest one art hash, as a row index, with its
    ``distance`` and the ``runner_up_distance`` to the nearest front image of another card."""

    image: int
    distance: int
    runner_up_distance: int | None


def nearest_art(images: HashedImages, digests: list[str]) -> list[ArtMatch]:
    """Find the front image whose art window is nearest each art hash."""
    queries = _words(digests)
    every_row = np.full_like(queries, np.iinfo(np.uint64).max)

    fronts = np.flatnonzero(~images.is_back)
    distances = _distances(images.art_hashes[fronts], queries, every_row)
    nearest = distances.argmin(axis=1)
    card_codes = images.card_codes[fronts]

    return [
        ArtMatch(
            image=int(fronts[best]),
            distance=int(distances[i, best]),
            runner_up_distance=_runner_up(distances[i], best, card_codes),
        )
        for i, best in enumerate(nearest.tolist())
    ]


def _records(images: HashedImages, rows: list[int]) -> list[dict]:
    """The printing record of each image row, with the image's own ``image_path`` and
    ``is_back``."""
    print_ids = images.print_ids[rows].tolist()
    printings = get_printings(sorted(set(print_ids)))

    records = []
    for row, print_id in zip(rows, print_ids):
        printing = printings[print_id]
        records.append(
            {
                **printing,
                "image_path": images.image_paths[row],
                "is_back": bool(images.is_back[row]) or printing["is_back"],
            }
        )
    return records


def match_image_hashes(digests: list[str]) -> list[dict]:
    """
    Find the printing whose image is nearest each perceptual hash.

    Parameters
    ----------
    digests : list of str
        Hashes as :func:`~yasuki_core.image_hash.dhash` writes them, 64 hex digits each.

    Returns
    -------
    matches : list of dict
        One record per digest, in order: the nearest printing's ``print_id``, ``set_name`` and
        ``image_path``, its card's ``card_id``, ``name``, ``extended_title``, ``decks``, ``types``
        and ``is_back``, and ``distance``, the number of bits the two hashes differ in. Every digest
        gets its nearest printing however far, so the caller decides what distance is a match.
        ``runner_up_distance`` is the distance to the nearest printing of any other card, or None
        when there is none. It equals ``distance`` when two cards are equally near.

        A record of the printing fields sits under ``frame``: the printing nearest the rows
        outside its own art window, as :func:`nearest_images` finds it, with ``distance`` counted
        over those rows, ``art_distance`` over the rows inside the window, and ``art_rect``, the
        window (left, top, right, bottom) as fractions of the image.
    """
    if not digests:
        return []
    images = load_hashed_images()
    found = nearest_images(images, digests)

    matches = _records(images, [match.image for match in found])
    frames = _records(images, [match.frame for match in found])
    for match, frame, nearest in zip(matches, frames, found, strict=True):
        match["distance"] = nearest.distance
        match["runner_up_distance"] = nearest.runner_up_distance
        frame["distance"] = nearest.frame_distance
        frame["art_distance"] = nearest.art_distance
        frame["art_rect"] = images.art_rects[nearest.frame]
        match["frame"] = frame
    return matches


def match_art_hashes(digests: list[str]) -> list[dict]:
    """
    Find the printing whose art window is nearest each art hash.

    Parameters
    ----------
    digests : list of str
        Hashes of an image's art window cut by :func:`~yasuki_core.card_art.art_hash_box`, 64 hex
        digits each.

    Returns
    -------
    matches : list of dict
        One record per digest, in order, with the printing fields of a :func:`match_image_hashes`
        record, ``distance`` counted between art hashes, and ``runner_up_distance``. Unrelated art
        is about as far from every card, and two cards that share art are equally near, so the gap
        between the two distances says whether the nearest printing is the art's source.
    """
    if not digests:
        return []
    images = load_hashed_images()
    found = nearest_art(images, digests)

    matches = _records(images, [match.image for match in found])
    for match, nearest in zip(matches, found, strict=True):
        match["distance"] = nearest.distance
        match["runner_up_distance"] = nearest.runner_up_distance
    return matches
