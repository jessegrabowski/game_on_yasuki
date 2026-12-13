from yasuki_core.engine.intent_handlers import apply_intent
from yasuki_core.engine.intents import Attach, GiveControl
from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.table import TableState, ZoneKey, ZoneRole
from yasuki_core.game_pieces.constants import AttachmentType
from yasuki_core.game_pieces.counters import WEALTH
from yasuki_web.counting import count_printed
from yasuki_web.schemas import CountedStat

from tests.yasuki_core.engine.builders import (
    attachment,
    holding,
    personality,
    put_in_play,
    sensei,
    stronghold,
)

P1, P2 = PlayerId.P1, PlayerId.P2


def _armies():
    """Kisada (3F) leads an Ashigaru (2F) and wields a Tetsubo (+2F). Across the line a bowed Toku
    (2F) leads an unbowed Archer (1F)."""
    table = TableState.empty_two_seat()
    kisada = put_in_play(table, personality("kisada", force=3))
    put_in_play(table, attachment("ashigaru", attachment_type=AttachmentType.FOLLOWER, force=2))
    put_in_play(table, attachment("tetsubo", force_modifier=2))
    toku = put_in_play(table, personality("toku", owner=P2, force=2))
    put_in_play(
        table, attachment("archer", owner=P2, attachment_type=AttachmentType.FOLLOWER, force=1)
    )
    apply_intent(table, P1, Attach("ashigaru", "kisada"))
    apply_intent(table, P1, Attach("tetsubo", "kisada"))
    apply_intent(table, P2, Attach("archer", "toku"))
    toku.bow()
    return table, kisada, toku


def _totals(count):
    return [(tally.seat, tally.total) for tally in count.tallies]


def _rows(rows):
    return [(row.card.id, row.value, row.counts) for row in rows]


def test_any_member_of_a_unit_counts_the_whole_unit_once():
    table, _, _ = _armies()

    count = count_printed(table, CountedStat.FORCE, ["tetsubo", "kisada", "ashigaru"])

    assert _totals(count) == [(P1, 7)]
    assert _rows(count.tallies[0].rows) == [("kisada", 7, True)]


def test_a_unit_breaks_down_into_its_cards_personality_first():
    table, _, _ = _armies()

    (unit,) = count_printed(table, CountedStat.FORCE, ["kisada"]).tallies[0].rows

    assert _rows(unit.breakdown) == [
        ("kisada", 3, True),
        ("tetsubo", 2, True),
        ("ashigaru", 2, True),
    ]


def test_force_is_tallied_per_seat_and_a_bowed_personality_is_struck_from_his_unit():
    table, _, _ = _armies()

    count = count_printed(table, CountedStat.FORCE, ["kisada", "archer"])

    assert _totals(count) == [(P1, 7), (P2, 1)]
    (toku,) = count.tallies[1].rows
    assert _rows(toku.breakdown) == [("toku", 2, False), ("archer", 1, True)]


def test_a_unit_that_adds_nothing_is_struck_at_its_unbowed_force():
    table, _, toku = _armies()
    table.cards_by_id["archer"].bow()

    count = count_printed(table, CountedStat.FORCE, ["toku"])

    assert _totals(count) == [(P2, 0)]
    assert _rows(count.tallies[0].rows) == [("toku", 3, False)]


def test_a_personality_alone_has_no_breakdown():
    table = TableState.empty_two_seat()
    put_in_play(table, personality("hida", force=4))

    (row,) = count_printed(table, CountedStat.FORCE, ["hida"]).tallies[0].rows

    assert row.breakdown == ()


def test_a_selected_face_down_member_is_left_out_and_reported_once():
    table, _, _ = _armies()
    table.cards_by_id["ashigaru"].turn_face_down()

    count = count_printed(table, CountedStat.FORCE, ["kisada", "ashigaru"])

    assert _totals(count) == [(P1, 5)]
    assert count.face_down == 1


def test_a_face_down_member_of_a_counted_unit_is_left_out_and_reported():
    table, _, _ = _armies()
    table.cards_by_id["ashigaru"].turn_face_down()

    count = count_printed(table, CountedStat.FORCE, ["tetsubo"])

    assert _totals(count) == [(P1, 5)]
    assert count.face_down == 1


def test_a_face_down_leader_drops_his_unit_and_is_reported():
    table, _, _ = _armies()
    table.cards_by_id["kisada"].turn_face_down()

    count = count_printed(table, CountedStat.FORCE, ["tetsubo"])

    assert count.tallies == ()
    assert count.face_down == 1


def test_a_given_personality_is_tallied_under_the_seat_controlling_him():
    table, _, _ = _armies()
    apply_intent(table, P1, GiveControl("kisada"))

    count = count_printed(table, CountedStat.FORCE, ["kisada"])

    assert _totals(count) == [(P2, 7)]


def test_a_card_stacked_behind_the_other_seats_personality_counts_in_his_unit():
    table, _, _ = _armies()
    put_in_play(table, attachment("naginata", owner=P2, force_modifier=1))
    apply_intent(table, P2, Attach("naginata", "kisada"))

    count = count_printed(table, CountedStat.FORCE, ["naginata"])

    assert _totals(count) == [(P1, 8)]


def test_ids_off_the_battlefield_or_unknown_add_nothing():
    table, _, _ = _armies()
    in_hand = attachment("katana", force_modifier=3)
    table.cards_by_id["katana"] = in_hand
    table.zones[ZoneKey(P1, ZoneRole.HAND)].add(in_hand)

    count = count_printed(table, CountedStat.FORCE, ["katana", "gone", "kisada"])

    assert _totals(count) == [(P1, 7)]
    assert count.face_down == 0


def test_a_bowed_stronghold_strikes_its_sensei_with_it():
    table = TableState.empty_two_seat()
    keep = put_in_play(table, stronghold(P1, gold_production=5))
    put_in_play(table, sensei(P1, gold_production=1))
    keep.bow()

    count = count_printed(table, CountedStat.GOLD, [keep.id])

    assert _totals(count) == [(P1, 0)]
    (row,) = count.tallies[0].rows
    assert _rows([row, *row.breakdown]) == [
        (keep.id, 6, False),
        (keep.id, 5, False),
        ("P1-sensei", 1, False),
    ]


def test_gold_strikes_a_bowed_holding_and_breaks_a_stronghold_down_with_its_sensei():
    table = TableState.empty_two_seat()
    keep = put_in_play(table, stronghold(P1, gold_production=5))
    put_in_play(table, sensei(P1, gold_production=1))
    put_in_play(table, holding("mine", gold_production=2))
    spent = put_in_play(table, holding("spent", gold_production=3))
    put_in_play(table, personality("kisada"))
    spent.bow()

    count = count_printed(table, CountedStat.GOLD, [keep.id, "mine", "spent", "kisada"])

    assert _totals(count) == [(P1, 8)]
    stronghold_row, *holdings = count.tallies[0].rows
    assert _rows(stronghold_row.breakdown) == [(keep.id, 5, True), ("P1-sensei", 1, True)]
    assert _rows([stronghold_row, *holdings]) == [
        (keep.id, 6, True),
        ("mine", 2, True),
        ("spent", 3, False),
    ]


def test_gold_adds_every_counters_gold_and_floors_a_card_at_zero():
    table = TableState.empty_two_seat()
    keep = put_in_play(table, stronghold(P1, gold_production=5))
    tutor = put_in_play(table, sensei(P1, gold_production=1))
    mine = put_in_play(table, holding("mine", gold_production=2))
    barren = put_in_play(table, holding("barren", gold_production=1))
    keep.adjust_counter(WEALTH.key, 1)
    tutor.adjust_counter("plus1gp", 1)
    mine.adjust_counter(WEALTH.key, 2)
    mine.adjust_counter("minus1gp", 1)
    barren.adjust_counter("minus2gp", 1)

    count = count_printed(table, CountedStat.GOLD, [keep.id, "mine", "barren"])

    assert _totals(count) == [(P1, 11)]
    stronghold_row, *holdings = count.tallies[0].rows
    assert _rows(stronghold_row.breakdown) == [(keep.id, 6, True), (tutor.id, 2, True)]
    assert _rows(holdings) == [("mine", 3, True), ("barren", 0, True)]
