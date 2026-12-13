from dataclasses import dataclass

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.units.composition import (
    printed_unit_contributions,
    printed_unit_force,
)
from yasuki_core.engine.table import TableState, recorded_controller, unit_members
from yasuki_core.game_pieces.cards import L5RCard
from yasuki_core.game_pieces.counters import counter_from_key
from yasuki_core.game_pieces.prints import (
    HoldingPrint,
    PersonalityPrint,
    SenseiPrint,
    StrongholdPrint,
)
from yasuki_web.schemas import CountedStat


@dataclass(frozen=True, slots=True)
class CountRow:
    """A counted card, the value it brings, whether that value counts toward the total, and the
    cards it is made of when it stands for more than itself."""

    card: L5RCard
    value: int
    counts: bool
    breakdown: tuple["CountRow", ...] = ()


@dataclass(frozen=True, slots=True)
class Tally:
    """One seat's share of a count, one row per unit or card, in selection order."""

    seat: PlayerId
    rows: tuple[CountRow, ...]

    @property
    def total(self) -> int:
        return sum(row.value for row in self.rows if row.counts)


@dataclass(frozen=True, slots=True)
class Count:
    """A printed count over a selection, one tally per seat that controls a counted card, and how
    many face-down cards the count met and left out."""

    stat: CountedStat
    tallies: tuple[Tally, ...]
    face_down: int


def count_printed(state: TableState, stat: CountedStat, card_ids: list[str]) -> Count:
    """Count ``stat`` over the battlefield cards ``card_ids`` names, from printed values.

    Force counts each unit a selected card belongs to once, led by its Personality, as its army
    would contribute it at battle resolution: a bowed card drops out unless Elite. Gold counts the
    selected Holdings and Strongholds, a Stronghold with its seat's Sensei, each with the Gold its
    counters add, and a bowed one drops out. A card that drops out keeps its row, marked as not counting. Any other selected card, and
    any id not on the battlefield, adds nothing. Face-down cards are left out, whether selected or
    met in a counted unit, since the count is shown to both seats.
    """
    on_battlefield = {card.id: card for card in state.battlefield.cards}
    selected = [
        on_battlefield[card_id] for card_id in dict.fromkeys(card_ids) if card_id in on_battlefield
    ]
    face_down = {card.id for card in selected if not card.face_up}
    face_up = [card for card in selected if card.face_up]
    if stat is CountedStat.FORCE:
        rows, hidden_in_units = _force_rows(state, face_up)
        face_down |= hidden_in_units
    else:
        rows = _gold_rows(state, face_up)

    by_seat: dict[PlayerId, list[CountRow]] = {}
    for row in rows:
        by_seat.setdefault(recorded_controller(state, row.card), []).append(row)
    tallies = tuple(Tally(seat, tuple(by_seat[seat])) for seat in PlayerId if seat in by_seat)
    return Count(stat, tallies, face_down=len(face_down))


def _force_rows(state: TableState, cards: list[L5RCard]) -> tuple[list[CountRow], set[str]]:
    """A row for each face-up unit leader, broken down by card when he leads more than himself,
    and the ids of the face-down leaders and members left out."""
    face_down: set[str] = set()
    leaders = dict.fromkeys(
        leader for card in cards if (leader := _unit_leader(state, card)) is not None
    )
    rows = []
    for leader in leaders:
        if not leader.face_up:
            face_down.add(leader.id)
            continue
        members = unit_members(state, leader)[1:]
        face_down.update(member.id for member in members if not member.face_up)
        shown = [member for member in members if member.face_up]
        contributions = printed_unit_contributions(leader, shown, in_battle_resolution=True)
        counts = any(contribution.counts for contribution in contributions)
        # A unit that adds nothing shows the Force it would bring unbowed, so the struck row still
        # says what was left out.
        value = printed_unit_force(leader, shown, in_battle_resolution=counts)
        breakdown = tuple(
            CountRow(contribution.card, contribution.force, contribution.counts)
            for contribution in contributions
        )
        rows.append(CountRow(leader, value, counts, breakdown if shown else ()))
    return rows, face_down


def _unit_leader(state: TableState, card: L5RCard) -> L5RCard | None:
    if isinstance(card.printed, PersonalityPrint):
        return card
    personality_id = state.units.get(card.id)
    return None if personality_id is None else state.cards_by_id[personality_id]


def _gold_rows(state: TableState, cards: list[L5RCard]) -> list[CountRow]:
    """A row for each selected Holding and Stronghold, a bowed one struck, and a Stronghold broken
    down with its seat's Sensei, whose Gold it carries."""
    rows = []
    for card in cards:
        if isinstance(card.printed, HoldingPrint):
            rows.append(CountRow(card, _gold_production(card), not card.bowed))
        elif isinstance(card.printed, StrongholdPrint):
            rows.append(_stronghold_row(state, card))
    return rows


def _stronghold_row(state: TableState, stronghold: L5RCard) -> CountRow:
    counts = not stronghold.bowed
    senseis = [
        CountRow(sensei, _gold_production(sensei), counts)
        for sensei in state.battlefield.cards
        if isinstance(sensei.printed, SenseiPrint) and sensei.owner is stronghold.owner
    ]
    own_gold = _gold_production(stronghold)
    value = own_gold + sum(sensei.value for sensei in senseis)
    if not senseis:
        return CountRow(stronghold, value, counts)
    own = CountRow(stronghold, own_gold, counts)
    return CountRow(stronghold, value, counts, (own, *senseis))


def _gold_production(card: L5RCard) -> int:
    """Printed Gold Production plus every counter's per-count Gold delta, floored at zero."""
    counter_gold = sum(
        counter_from_key(key).gold_production * count for key, count in card.counters.items()
    )
    return max(0, card.gold_production + counter_gold)
