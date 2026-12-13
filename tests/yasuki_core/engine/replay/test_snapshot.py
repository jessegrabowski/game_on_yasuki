import json

from yasuki_core.engine.players import PlayerId
from yasuki_core.engine.replay.snapshot import (
    InitialRecord,
    build_initial_state,
    decode_initial,
    encode_initial,
)
from yasuki_core.engine.table import TableState


def test_the_force_counters_survive_a_round_trip_through_real_json():
    state = TableState.empty_two_seat()
    state.seats[PlayerId.P2].force_counter = 11
    state.force_counter_shown = True

    payload = json.loads(json.dumps(encode_initial(InitialRecord.from_state(state))))
    rebuilt = build_initial_state(decode_initial(payload))

    assert rebuilt.seats[PlayerId.P2].force_counter == 11
    assert rebuilt.force_counter_shown


def test_a_record_without_the_counters_rebuilds_them_hidden_at_zero():
    payload = encode_initial(InitialRecord.from_state(TableState.empty_two_seat()))
    del payload["force_counter_shown"]
    for seat in payload["seats"]:
        del seat["info"]["force_counter"]

    rebuilt = build_initial_state(decode_initial(payload))

    assert not rebuilt.force_counter_shown
    assert rebuilt.seats[PlayerId.P1].force_counter == 0
