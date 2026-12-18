from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.rules.stats.calculation import effective_stat
from yasuki_core.engine.rules.stats.card_values import effective_force, effective_personal_honor
from yasuki_core.engine.rules.stats.stat_limits import Limits, province_stat_limit
from yasuki_core.engine.rules.vocabulary.modifiers import Duration, Minimum, Modifier, Stat
from yasuki_core.engine.table import ZoneKey, ZoneRole
from yasuki_core.engine.zones import ProvinceZone

from tests.yasuki_core.engine.builders import (
    holding,
    personality,
    put_in_play,
    stronghold,
    two_seat_game,
)

P1 = PlayerId.P1
FIRST = ZoneKey(P1, ZoneRole.PROVINCE, 0)


def _force_between_one_and_three_for_the_bowed(game, source, holder, stat):
    if stat is not Stat.FORCE or not holder.bowed:
        return Limits()
    return Limits(minimum=1, maximum=3)


def test_a_limit_reaches_the_cards_its_handler_names_and_only_the_stat_it_names(limiting):
    limiting("limit_probe", _force_between_one_and_three_for_the_bowed)
    game = two_seat_game()
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    upright = put_in_play(game, personality("upright", force=5, chi=5))
    strong = put_in_play(game, personality("strong", force=5, chi=5))
    weak = put_in_play(game, personality("weak", force=0))
    strong.bow()
    weak.bow()

    assert effective_force(game, upright) == 5
    assert effective_force(game, strong) == 3
    assert effective_force(game, weak) == 1
    assert effective_stat(game, strong, Stat.CHI) == 5


def test_a_limit_ends_when_its_card_leaves_play(limiting):
    limiting("limit_probe", _force_between_one_and_three_for_the_bowed)
    game = two_seat_game()
    shrine = put_in_play(game, holding("shrine", printed_id="limit_probe"))
    strong = put_in_play(game, personality("strong", force=5))
    strong.bow()

    game.table.battlefield.remove(shrine)

    assert effective_force(game, strong) == 5


def test_the_most_restrictive_of_a_recorded_minimum_and_a_texts_wins(limiting):
    limiting("limit_probe", lambda game, source, holder, stat: Limits(minimum=2))
    game = two_seat_game()
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    hero = put_in_play(game, personality("hero", force=0))

    assert effective_force(game, hero) == 2

    game.ongoing.append(Minimum("src", hero.id, Stat.FORCE, 4, Duration.UNTIL_END_OF_TURN))

    assert effective_force(game, hero) == 4


def test_the_most_restrictive_of_two_texts_limits_wins(limiting):
    limiting("loose_probe", lambda game, source, holder, stat: Limits(minimum=1, maximum=5))
    limiting("tight_probe", lambda game, source, holder, stat: Limits(minimum=2, maximum=3))
    game = two_seat_game()
    put_in_play(game, holding("loose", printed_id="loose_probe"))
    put_in_play(game, holding("tight", printed_id="tight_probe"))
    strong = put_in_play(game, personality("strong", force=6))
    weak = put_in_play(game, personality("weak", force=0))

    assert effective_force(game, strong) == 3
    assert effective_force(game, weak) == 2


def test_a_texts_maximum_does_not_loosen_the_dishonorable_maximum(limiting):
    limiting("limit_probe", lambda game, source, holder, stat: Limits(maximum=2))
    game = two_seat_game()
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    disgraced = put_in_play(game, personality("disgraced", personal_honor=3))

    assert effective_personal_honor(game, disgraced) == 2

    disgraced.dishonor()

    assert effective_personal_honor(game, disgraced) == 0


def test_a_recorded_minimum_above_a_texts_maximum_cancels_both(limiting):
    limiting("limit_probe", lambda game, source, holder, stat: Limits(maximum=3))
    game = two_seat_game()
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    hero = put_in_play(game, personality("hero", force=6))
    game.ongoing.append(Minimum("src", hero.id, Stat.FORCE, 4, Duration.UNTIL_END_OF_TURN))

    assert effective_force(game, hero) == 6


def test_a_texts_minimum_floors_a_provinces_strength_and_no_cards_stat(limiting):
    limiting(
        "limit_probe",
        lambda game, source, province: Limits(minimum=5),
        decorator=province_stat_limit,
    )
    game = two_seat_game()
    fortress = put_in_play(game, stronghold(P1, province_strength=2))
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    game.table.zones[FIRST] = ProvinceZone(owner=P1)

    assert effective_stat(game, FIRST, Stat.PROVINCE_STRENGTH) == 5
    assert effective_stat(game, fortress, Stat.PROVINCE_STRENGTH) == 2


def test_a_recorded_minimum_above_a_texts_maximum_cancels_both_on_a_province(limiting):
    limiting(
        "limit_probe",
        lambda game, source, province: Limits(maximum=3),
        decorator=province_stat_limit,
    )
    game = two_seat_game()
    put_in_play(game, stronghold(P1, province_strength=6))
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    game.table.zones[FIRST] = ProvinceZone(owner=P1)

    assert effective_stat(game, FIRST, Stat.PROVINCE_STRENGTH) == 3

    game.ongoing.append(
        Minimum("src", FIRST, Stat.PROVINCE_STRENGTH, 4, Duration.UNTIL_END_OF_TURN)
    )

    assert effective_stat(game, FIRST, Stat.PROVINCE_STRENGTH) == 6


def test_a_maximum_caps_a_provinces_strength_and_leaves_a_penalty_in_force(limiting):
    limiting(
        "limit_probe",
        lambda game, source, province: Limits(maximum=4) if province == FIRST else Limits(),
        decorator=province_stat_limit,
    )
    game = two_seat_game()
    put_in_play(game, stronghold(P1, province_strength=4))
    put_in_play(game, holding("shrine", printed_id="limit_probe"))
    game.table.zones[FIRST] = ProvinceZone(owner=P1)
    walls = Modifier("src", FIRST, Stat.PROVINCE_STRENGTH, 3, Duration.UNTIL_END_OF_TURN)
    game.ongoing.append(walls)

    assert effective_stat(game, FIRST, Stat.PROVINCE_STRENGTH) == 4

    game.ongoing.append(
        Modifier("src", FIRST, Stat.PROVINCE_STRENGTH, -5, Duration.UNTIL_END_OF_TURN)
    )

    assert effective_stat(game, FIRST, Stat.PROVINCE_STRENGTH) == 2
