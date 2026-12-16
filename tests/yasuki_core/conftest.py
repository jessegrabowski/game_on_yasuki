import pytest

from yasuki_core.install.card_index import DEFAULT_CARDS_PATH
from yasuki_core.install.registration_audit import DEFAULT_SET_INFO_PATH, CardPrintings


@pytest.fixture(scope="session")
def printings() -> CardPrintings:
    return CardPrintings.load(DEFAULT_CARDS_PATH, DEFAULT_SET_INFO_PATH)
