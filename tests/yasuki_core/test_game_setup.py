import pytest
from numpy.random import default_rng

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import DeckKey, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import Side
from yasuki_core.game_pieces.prints import StrongholdPrint
from yasuki_core.game_setup import build_state_from_deck
from yasuki_core.ruleset import SHATTERED_EMPIRE, THREE_DYNASTIES

# The only real decklist in the repo is the one the desktop client bundles. Core has no deck asset
# of its own, and inventing one to avoid the import would be a second thing to keep current.
from yasuki_gui.session import DEMO_DECK_PATH


pytestmark = pytest.mark.db

DECKS = DEMO_DECK_PATH.parent


def _hand_ids(state, seat: PlayerId = PlayerId.P1) -> tuple[str, ...]:
    return tuple(card.id for card in state.zones[ZoneKey(seat, ZoneRole.HAND)].cards)


def _provinces(state, seat):
    return [k for k in state.zones if k.owner is seat and k.role is ZoneRole.PROVINCE]


def test_bundled_deck_deals_both_seats():
    state, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(7))
    for seat in PlayerId:
        assert len(_provinces(state, seat)) == 4
        assert state.zones[ZoneKey(seat, ZoneRole.HAND)].cards
        assert state.decks[DeckKey(seat, Side.DYNASTY)].cards
        assert state.decks[DeckKey(seat, Side.FATE)].cards


def test_a_separate_opponent_deck_still_deals_both_seats():
    # The two decks resolve independently; passing the opponent path explicitly (here the same
    # bundled deck) still yields a fully dealt two-seat table.
    state, _ = build_state_from_deck(
        DEMO_DECK_PATH,
        opponent_deck_path=DEMO_DECK_PATH,
        ruleset=SHATTERED_EMPIRE,
        rng=default_rng(7),
    )
    for seat in PlayerId:
        assert len(_provinces(state, seat)) == 4
        assert state.decks[DeckKey(seat, Side.DYNASTY)].cards


def test_a_mirror_match_resolves_the_deck_once(monkeypatch):
    # Both seats share a decklist, so the card lookup should happen once. Resolving twice is a
    # second round trip to the database for an answer already in hand.
    import yasuki_core.game_setup as game_setup

    real = game_setup.get_cards_by_names
    calls = []

    def counting(names, **options):
        calls.append(names)
        return real(names, **options)

    monkeypatch.setattr(game_setup, "get_cards_by_names", counting)
    build_state_from_deck(
        DEMO_DECK_PATH,
        opponent_deck_path=DEMO_DECK_PATH,
        ruleset=SHATTERED_EMPIRE,
        rng=default_rng(7),
    )

    assert len(calls) == 1


def test_bundled_deck_resolves_art_swaps():
    # The spider deck carries {art: ...} entries; resolving them against the DB attaches art_swap
    # payloads, the data the renderer needs for a custom printing.
    state, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(7))
    assert any(card.art_swap for card in state.cards_by_id.values())


def test_the_same_seed_deals_the_same_board():
    first, first_leads = build_state_from_deck(
        DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(42)
    )
    second, second_leads = build_state_from_deck(
        DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(42)
    )

    assert _hand_ids(first) == _hand_ids(second)
    # Turn order is drawn from the same generator, so it reproduces with the hands or not at all.
    assert first_leads is second_leads


def test_a_different_seed_deals_a_different_board():
    """What a Monte Carlo run varies. Without this the harness would run the same game N times and
    report a distribution with no spread."""
    first, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(42))
    second, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(43))

    assert _hand_ids(first) != _hand_ids(second)


def test_dealing_without_a_seed_varies_between_games():
    """A repeated opening is a defect in a game, so the default draws from system entropy. Ten
    deals of a 40-card deck colliding by chance is far beyond negligible."""
    deals = {
        _hand_ids(build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE)[0])
        for _ in range(10)
    }

    assert len(deals) > 1


def _stronghold(state, seat):
    return next(
        card
        for card in state.battlefield.cards
        if card.owner is seat and isinstance(card.printed, StrongholdPrint)
    )


def test_the_lower_honor_seat_goes_second_with_its_stronghold_flipped():
    """Turn order belongs to the deal, not to whichever client happens to run it, so both the
    desktop and the web surface get it from here."""
    lion = DECKS / "lion_starter.yaml"
    state, first = build_state_from_deck(
        DEMO_DECK_PATH, opponent_deck_path=lion, ruleset=SHATTERED_EMPIRE, rng=default_rng(7)
    )

    second = PlayerId.P2 if first is PlayerId.P1 else PlayerId.P1
    assert state.seats[second].honor < state.seats[first].honor
    assert _stronghold(state, second).showing_back
    assert not _stronghold(state, first).showing_back


@pytest.mark.parametrize("arc, dealt", [(THREE_DYNASTIES, 1), (SHATTERED_EMPIRE, 0)])
def test_three_dynasties_deals_the_second_player_a_bowed_bamboo_harvesters(arc, dealt):
    deck = DECKS / "three_dynasties_unicorn_starter.yaml"
    state, first = build_state_from_deck(deck, ruleset=arc, rng=default_rng(7))

    harvesters = [
        card for card in state.battlefield.cards if card.printed_id == "bamboo_harvesters"
    ]

    assert len(harvesters) == dealt
    assert all(card.owner is not first and card.bowed for card in harvesters)


def test_a_listed_bamboo_harvesters_is_left_as_dealt_outside_three_dynasties(tmp_path):
    listed = (
        (DECKS / "three_dynasties_unicorn_starter.yaml")
        .read_text()
        .replace("Pre-Game: # (2)\n", "Pre-Game: # (3)\n  - Bamboo Harvesters [Three Dynasties]\n")
    )
    deck = tmp_path / "listed.yaml"
    deck.write_text(listed)

    state, _ = build_state_from_deck(deck, ruleset=SHATTERED_EMPIRE, rng=default_rng(7))

    harvesters = [
        card for card in state.battlefield.cards if card.printed_id == "bamboo_harvesters"
    ]
    assert [card.bowed for card in harvesters] == [False, False]


def test_a_mirror_match_still_settles_turn_order():
    """Equal honor is the common case for a mirror, and it is drawn rather than defaulted. So one
    seat still goes second with its stronghold flipped."""
    state, first = build_state_from_deck(
        DEMO_DECK_PATH,
        opponent_deck_path=DEMO_DECK_PATH,
        ruleset=SHATTERED_EMPIRE,
        rng=default_rng(7),
    )

    second = PlayerId.P2 if first is PlayerId.P1 else PlayerId.P1
    assert state.seats[first].honor == state.seats[second].honor
    assert _stronghold(state, second).showing_back
    assert not _stronghold(state, first).showing_back


def test_the_flipped_stronghold_plays_as_its_back_face():
    """The bundled deck's Dark Capital prints 7 Province Strength on its front and 9 on its back,
    and the back is its own card id, so the seat that goes second reads the back's."""
    state, first = build_state_from_deck(
        DEMO_DECK_PATH,
        opponent_deck_path=DEMO_DECK_PATH,
        ruleset=SHATTERED_EMPIRE,
        rng=default_rng(7),
    )
    second = PlayerId.P2 if first is PlayerId.P1 else PlayerId.P1

    flipped, upright = _stronghold(state, second), _stronghold(state, first)
    assert (flipped.printed_id, flipped.province_strength) == (
        "the_dark_capital_of_the_spider__back",
        9,
    )
    assert (upright.printed_id, upright.province_strength) == ("the_dark_capital_of_the_spider", 7)


def test_rulebook_proxies_reach_a_table_whatever_the_decks_hold():
    """ShE datasheet: the Favor is available to every player, so it reaches the table even though no
    card in the dealt decks creates it."""
    state, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(7))
    assert "imperial_favor" in state.creatable_tokens
    # The deck's own tokens have to survive the merge that adds the proxy.
    assert set(state.creatable_tokens) > {"imperial_favor"}


def _wording(state, card_id: str) -> str:
    return next(
        card.printed.text
        for card in state.cards_by_id.values()
        if card.printed.printed_id == card_id
    )


def test_a_card_is_dealt_with_the_wording_of_the_games_ruleset():
    # Chuda Jomei has a Shattered Empire printing and a later Three Dynasties one that reworded
    # the Honor loss, so the newest printing is not the one a Shattered Empire game reads.
    state, _ = build_state_from_deck(DEMO_DECK_PATH, ruleset=SHATTERED_EMPIRE, rng=default_rng(7))

    assert _wording(state, "chuda_jomei").startswith("After Jomei enters play, lose 3 Honor.")
