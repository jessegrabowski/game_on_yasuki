import httpx
import pytest

from yasuki_core.database import get_cards_by_names
from yasuki_core.decklist import parse_deck_yaml
from yasuki_core.engine.players import PlayerId
from yasuki_core.game_pieces.factory import resolve_decklist
from yasuki_web.auth import SESSION_COOKIE
from yasuki_web.dev_room import SAMPLE_DECKS, DevLoginUnavailable, sign_in


@pytest.mark.db
@pytest.mark.parametrize("deck", SAMPLE_DECKS)
def test_every_entry_of_a_sample_deck_resolves_to_a_card(deck):
    parsed = parse_deck_yaml(SAMPLE_DECKS[deck])
    names = [
        entry["name"] for section in ("pre_game", "dynasty", "fate") for entry in parsed[section]
    ]

    resolved = resolve_decklist(parsed, get_cards_by_names(names), PlayerId.P1)

    assert resolved.unresolved == []


def test_a_failing_sign_in_names_the_status_it_failed_with(monkeypatch):
    def server_error(url, params):
        return httpx.Response(500, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", server_error)

    with pytest.raises(httpx.HTTPStatusError, match="500"):
        sign_in("http://server", "ada")


def test_sign_in_reads_the_session_cookie_off_the_login_redirect(monkeypatch):
    def login_redirect(url, params):
        return httpx.Response(
            302,
            headers={"location": "/play", "set-cookie": f"{SESSION_COOKIE}=token-for-ada; Path=/"},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(httpx, "get", login_redirect)

    assert sign_in("http://server", "ada") == "token-for-ada"


def test_sign_in_against_a_server_without_dev_login_says_how_to_enable_it(monkeypatch):
    def not_found(url, params):
        return httpx.Response(404, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", not_found)

    with pytest.raises(DevLoginUnavailable, match="YASUKI_DEV_LOGIN"):
        sign_in("http://server", "ada")
