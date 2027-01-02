import numpy as np
import pytest

from yasuki_core.card_art import art_rect
from yasuki_core.database import get_db_connection
from yasuki_core.image_hash import row_mask
from yasuki_core.image_match import (
    HashedImages,
    _words,
    match_art_hashes,
    match_image_hashes,
    nearest_art,
    nearest_images,
)

BLANK = "0000" * 16


def digest(*set_rows: int) -> str:
    """A hash whose 16 bits are set in each of the given grid rows and clear in the rest."""
    return "".join("ffff" if row in set_rows else "0000" for row in range(16))


def images(*rows: tuple) -> HashedImages:
    """A table of (card, dhash, art_dhash, first art row, last art row, is_back) rows."""
    cards, hashes, art_hashes, first_rows, last_rows, backs = zip(*rows)
    masks = [row_mask(first / 16, (last + 1) / 16) for first, last in zip(first_rows, last_rows)]
    return HashedImages(
        print_ids=np.arange(len(rows)),
        card_codes=np.array(cards),
        is_back=np.array(backs),
        image_paths=tuple(f"sets/example/{i}.jpg" for i in range(len(rows))),
        hashes=_words(list(hashes)),
        art_hashes=_words(list(art_hashes)),
        art_rows=_words(masks),
        art_rects=tuple(
            (0.0, first / 16, 1.0, (last + 1) / 16) for first, last in zip(first_rows, last_rows)
        ),
    )


def test_nearest_images_reports_another_card_that_is_equally_near():
    table = images(
        (0, digest(0), BLANK, 2, 8, False),
        (1, digest(0), BLANK, 2, 8, False),
        (1, digest(0, 1, 2), BLANK, 2, 8, False),
    )

    [match] = nearest_images(table, [digest(0)])

    assert (match.image, match.distance, match.runner_up_distance) == (0, 0, 0)


def test_nearest_images_counts_the_frame_over_the_rows_of_the_frames_own_layout():
    # The image is card 1's frame, whose art window spans rows 2-8, around art no card has. Card 0
    # is nearest over the whole hash and has a smaller window, rows 4-8, so rows 2 and 3 count
    # against card 1 until the frame is measured over its own layout.
    table = images(
        (0, digest(10, 11, 12, 13, 14, 15), BLANK, 4, 8, False),
        (1, digest(2, 3, 4, 5, 6, 7, 8), BLANK, 2, 8, False),
    )

    [match] = nearest_images(table, [BLANK])

    assert (match.image, match.distance) == (0, 96)
    assert (match.frame, match.frame_distance, match.art_distance) == (1, 0, 112)


def test_nearest_images_keeps_the_whole_match_as_the_frame_when_frames_tie():
    # Two printings of one card share a frame and differ in art. The image is the second.
    table = images(
        (0, digest(4, 5), BLANK, 2, 8, False),
        (0, digest(6), BLANK, 2, 8, False),
    )

    [match] = nearest_images(table, [digest(6)])

    assert (match.image, match.frame, match.frame_distance, match.art_distance) == (1, 1, 0, 0)
    assert match.runner_up_distance is None


def test_nearest_art_reads_front_images_only_and_reports_the_nearest_other_card():
    table = images(
        (0, BLANK, digest(0), 2, 8, True),
        (1, BLANK, digest(0, 1), 2, 8, False),
        (2, BLANK, digest(0, 1, 2, 3), 2, 8, False),
    )

    [match] = nearest_art(table, [digest(0)])

    assert (match.image, match.distance, match.runner_up_distance) == (1, 16, 48)


def stored_hashes(column: str, card_ids: list[str], printing_id: str) -> dict[str, dict]:
    with get_db_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT pi.print_id, p.card_id, pi.role,
                substr(encode(bit_send(pi.{column}), 'hex'), 9) AS digest
            FROM print_images pi JOIN prints p ON p.print_id = pi.print_id
            WHERE p.card_id = ANY(%s) AND p.printing_id = %s
            """,
            (card_ids, printing_id),
        )
        return {(row["card_id"], row["role"]): row for row in cur.fetchall()}


@pytest.mark.db
def test_match_image_hashes_finds_the_printing_a_few_bits_away():
    stored = stored_hashes("dhash", ["bamboo_harvesters"], "three_dynasties")[
        ("bamboo_harvesters", "front")
    ]
    three_bits_off = f"{int(stored['digest'], 16) ^ 0b111:064x}"

    [match] = match_image_hashes([three_bits_off])

    assert (match["print_id"], match["card_id"]) == (stored["print_id"], "bamboo_harvesters")
    assert (match["distance"], match["set_name"]) == (3, "Three Dynasties")
    assert match["runner_up_distance"] > 40
    assert match["decks"] and match["is_back"] is False
    assert match["frame"]["card_id"] == "bamboo_harvesters"
    assert match["frame"]["art_distance"] <= 3


@pytest.mark.db
def test_match_image_hashes_names_the_frame_of_an_art_swap():
    stored = stored_hashes("dhash", ["fujin", "suzaku"], "three_dynasties")
    fujin = int(stored[("fujin", "front")]["digest"], 16)
    suzaku = int(stored[("suzaku", "front")]["digest"], 16)
    # The modern Personality art window spans hash rows 2 through 8 of 16.
    art_rows = int("0000" * 2 + "ffff" * 7 + "0000" * 7, 16)
    suzaku_art_in_fujin_frame = (suzaku & art_rows) | (fujin & ~art_rows)

    [match] = match_image_hashes([f"{suzaku_art_in_fujin_frame:064x}"])

    frame = match["frame"]
    assert (frame["card_id"], frame["distance"]) == ("fujin", 0)
    assert frame["art_distance"] > 20
    assert frame["art_rect"] == art_rect(("2016+", "Personality"))


@pytest.mark.db
def test_match_image_hashes_answers_in_the_order_asked():
    stored = stored_hashes("dhash", ["fujin", "suzaku"], "three_dynasties")
    digests = [stored[("fujin", "front")]["digest"], stored[("suzaku", "front")]["digest"]]

    assert [match["card_id"] for match in match_image_hashes(digests)] == ["fujin", "suzaku"]
    assert [match["card_id"] for match in match_image_hashes(digests[::-1])] == ["suzaku", "fujin"]


@pytest.mark.db
def test_match_image_hashes_reports_two_cards_that_share_one_image_hash():
    stored = stored_hashes("dhash", ["earthen_armor_3f", "earthen_armor_4f"], "empire_at_war")
    assert len({row["digest"] for row in stored.values()}) == 1

    [match] = match_image_hashes([stored[("earthen_armor_3f", "front")]["digest"]])

    assert (match["distance"], match["runner_up_distance"]) == (0, 0)


@pytest.mark.db
def test_match_art_hashes_finds_the_printing_with_that_art_and_the_nearest_other_card():
    digest = stored_hashes("art_dhash", ["fujin"], "three_dynasties")[("fujin", "front")]["digest"]
    two_bits_off = f"{int(digest, 16) ^ 0b11:064x}"

    [match] = match_art_hashes([two_bits_off])

    assert (match["card_id"], match["distance"]) == ("fujin", 2)
    assert match["runner_up_distance"] > 40


@pytest.mark.db
def test_match_image_hashes_marks_the_back_image_of_a_double_faced_printing():
    stored = stored_hashes("dhash", ["eternal_halls_of_the_shiba"], "soul_of_the_empire")
    back = stored[("eternal_halls_of_the_shiba", "back")]

    [match] = match_image_hashes([back["digest"]])

    assert (match["print_id"], match["distance"], match["is_back"]) == (back["print_id"], 0, True)
    assert (
        match["image_path"]
        != match_image_hashes([stored[("eternal_halls_of_the_shiba", "front")]["digest"]])[0][
            "image_path"
        ]
    )
