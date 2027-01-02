import numpy as np
import pytest

from yasuki_core.card_art import art_hash_box
from yasuki_core.image_hash import HASH_BITS, dhash, row_mask

# tests/yasuki_web/deck_builder/pdf-import.test.js hashes the same image and expects the same
# digest, which is what holds the Python and JavaScript implementations to one definition.
REFERENCE_DIGEST = "fda9fdabfdabfdaafdaafd2af92ae92a992a3929fb29fb21fb65fb45fb6df35d"
REFERENCE_ART_DIGEST = "f39af39bfb9bfb9bfb9bfb9bfbbbf1bbf7bbe7b3b7b777b7f7b7f7b6f7b7f7b7"
REFERENCE_WIDE_ART_DIGEST = "f7c8f7c6f7cef7cef74ef59ee39eeb9eef9eaf9caf9cef9cef9ce79ce79cef9c"


def reference_image() -> np.ndarray:
    y, x = np.mgrid[0:33, 0:40]
    channels = [(7 * x + 13 * y) % 256, (x * x + 3 * y) % 256, (x * y) % 256]
    return np.stack(channels, axis=-1).astype(np.uint8)


def differing_bits(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def test_dhash_of_the_reference_image():
    assert dhash(reference_image()) == REFERENCE_DIGEST


@pytest.mark.parametrize(
    "rect, digest",
    [
        ((0.048, 0.108, 0.955, 0.606), REFERENCE_ART_DIGEST),
        # A window wider than 3:2 whose height here is odd, so its trimmed width ends in .5.
        ((0.1, 0.2, 0.9, 0.55), REFERENCE_WIDE_ART_DIGEST),
    ],
)
def test_art_hash_of_the_reference_image_enlarged_four_times(rect, digest):
    image = np.repeat(np.repeat(reference_image(), 4, axis=0), 4, axis=1)
    height, width, _ = image.shape

    left, top, right, bottom = art_hash_box(rect, width, height)

    assert dhash(image[top:bottom, left:right]) == digest


def test_a_rescaled_image_hashes_within_a_few_bits_and_an_unrelated_one_does_not():
    image = reference_image()
    enlarged = np.repeat(np.repeat(image, 3, axis=0), 3, axis=1)
    unrelated = np.random.default_rng(0).integers(0, 256, size=image.shape, dtype=np.uint8)

    assert differing_bits(dhash(enlarged), REFERENCE_DIGEST) < HASH_BITS // 8
    assert differing_bits(dhash(unrelated), REFERENCE_DIGEST) > HASH_BITS // 4


def test_row_mask_selects_the_rows_wholly_inside_the_span():
    # Rows are 1/16 of the height. The span covers rows 2 and 3 and only part of rows 1 and 4.
    assert row_mask(0.1, 0.26) == "0000" * 2 + "ffff" * 2 + "0000" * 12
