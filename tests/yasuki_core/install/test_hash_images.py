import datetime
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pytest
from PIL import Image

from yasuki_core.card_art import art_rect
from yasuki_core.install.hash_images import (
    card_types,
    image_hashes,
    layout_art_rect,
    write_manifest_hashes,
)

SHA = "0" * 64
RECT = (0.1, 0.1, 0.9, 0.6)
MANIFEST = f"""\
set: 'Example: Set'
images:
- card_id: unhashed
  printing_id: example_set
  files:
  - role: front
    file: unhashed.png
    sha256: {SHA}
- card_id: 'on'
  printing_id: example_set
  files:
  - role: front
    file: half_hashed.png
    sha256: {SHA}
    dhash: stale
- card_id: absent
  printing_id: example_set
  files:
  - role: front
    file: absent.png
    sha256: {SHA}
"""


@pytest.fixture(scope="module")
def executor():
    with ProcessPoolExecutor(max_workers=1) as pool:
        yield pool


def art_rect_for(card_id, set_name):
    assert card_id in ("unhashed", "on")
    assert set_name == "Example: Set"
    return RECT


def test_write_manifest_hashes_fills_each_image_on_disk_once_and_rehash_corrects_a_stale_one(
    tmp_path, executor
):
    sets_dir = tmp_path / "sets"
    (sets_dir / "example_set").mkdir(parents=True)
    rng = np.random.default_rng(0)
    hashes = {}
    for name in ("unhashed", "half_hashed"):
        path = sets_dir / "example_set" / f"{name}.png"
        Image.fromarray(rng.integers(0, 256, size=(90, 64, 3), dtype=np.uint8)).save(path)
        hashes[name] = image_hashes(path, RECT)
    manifest = tmp_path / "example_set.yaml"
    manifest.write_text(MANIFEST, encoding="utf-8")

    assert write_manifest_hashes(manifest, sets_dir, art_rect_for, executor, rehash=False) == 2
    assert write_manifest_hashes(manifest, sets_dir, art_rect_for, executor, rehash=False) == 0

    def hashed(name):
        whole, art = hashes[name]
        return f"    sha256: {SHA}\n    dhash: {whole}\n    art_dhash: {art}\n"

    expected = MANIFEST.replace(
        f"    sha256: {SHA}\n- card_id: 'on'", hashed("unhashed") + "- card_id: 'on'"
    ).replace(f"    sha256: {SHA}\n    dhash: stale\n", hashed("half_hashed"))
    assert manifest.read_text(encoding="utf-8") == expected
    assert hashes["unhashed"][0] != hashes["unhashed"][1]

    stale = expected.replace(f"art_dhash: {hashes['unhashed'][1]}", f"art_dhash: {'0' * 64}")
    manifest.write_text(stale, encoding="utf-8")
    assert write_manifest_hashes(manifest, sets_dir, art_rect_for, executor, rehash=False) == 0
    assert write_manifest_hashes(manifest, sets_dir, art_rect_for, executor, rehash=True) == 1
    assert manifest.read_text(encoding="utf-8") == expected


def test_layout_art_rect_refuses_a_card_whose_types_are_unknown():
    card_types = {"fujin": ["Personality"]}
    dates = {"Three Dynasties": datetime.date(2017, 1, 1)}

    assert layout_art_rect(card_types, dates, "fujin", "Three Dynasties") == art_rect(
        ("2016+", "Personality")
    )
    with pytest.raises(KeyError):
        layout_art_rect(card_types, dates, "unknown", "Three Dynasties")


def test_card_types_reads_committed_set_files_and_sorts_a_cards_types(tmp_path):
    cards = "set: Example Set\ncards:\n- title: Bow of Air\n  types:\n  - Spell\n  - Item\n"
    (tmp_path / "example_set.yaml").write_text(cards, encoding="utf-8")
    (tmp_path / "scratch.local.yaml").write_text(
        cards.replace("Bow of Air", "Unfinished"), encoding="utf-8"
    )

    assert card_types(tmp_path) == {"bow_of_air": ["Item", "Spell"]}
