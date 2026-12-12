import asyncio

from yasuki_web.dev_room import (
    SAMPLE_DECKS,
    build_dealt_room,
    create_room,
    is_dealt,
    join,
    seat_opponent,
    send_chat,
    sign_in,
)


def test_create_deals_both_seats_and_fills_their_discards(live_server):
    room = asyncio.run(build_dealt_room(live_server, decks=("crab", "crane"), discards=2))

    async def watch():
        observer = await join(live_server, room, sign_in(live_server, "watcher"))
        await observer.close()
        return observer.seat, observer.view

    seat, view = asyncio.run(watch())

    assert seat is None
    assert view["dealt"]
    for key in ("P1:fate_discard", "P1:dynasty_discard", "P2:fate_discard", "P2:dynasty_discard"):
        assert len(view["zones"][key]) == 2


def test_an_opponent_readies_and_the_table_deals_when_the_host_readies(live_server):
    host_cookie = sign_in(live_server, "host")
    room = create_room(live_server, host_cookie, name="Opponent test")

    async def play():
        host = await join(live_server, room, host_cookie)
        opponent = asyncio.create_task(
            seat_opponent(live_server, room, account="opponent", deck="crane")
        )
        await host.snapshot(until=lambda view: view["seats"]["P2"]["ready"])
        await host.load_and_ready(SAMPLE_DECKS["crab"])
        view = await host.snapshot(until=is_dealt)
        await host.close()
        return await opponent, view

    opponent_seat, view = asyncio.run(play())

    assert opponent_seat == "P2"
    assert view["seats"]["P1"]["deck"] == "Sample Crab"
    assert view["seats"]["P2"]["deck"] == "Sample Crane"


def test_chat_lines_arrive_from_an_observer(live_server):
    host_cookie = sign_in(live_server, "listener")
    room = create_room(live_server, host_cookie, name="Chat test")

    async def listen():
        host = await join(live_server, room, host_cookie)
        sender = asyncio.create_task(
            send_chat(live_server, room, account="chatter", lines=["one", "two"], interval=0)
        )
        members = await host.receive(
            "MEMBERS",
            until=lambda frame: any(member["name"] == "Chatter" for member in frame["members"]),
        )
        heard = [(await host.receive("CHAT"))["text"] for _ in range(2)]
        await sender
        await host.close()
        return members, heard

    members, heard = asyncio.run(listen())

    chatter = next(member for member in members["members"] if member["name"] == "Chatter")
    assert not chatter["seated"]
    assert members["open_seats"] == 1
    assert heard == ["one", "two"]
