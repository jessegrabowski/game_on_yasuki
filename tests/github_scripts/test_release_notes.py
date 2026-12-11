import importlib.util
import io
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github" / "scripts" / "release_notes.py"


@pytest.fixture(scope="module")
def release_notes():
    spec = importlib.util.spec_from_file_location("release_notes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pull_request(release_notes, number, *labels, files=(), title="A change"):
    return release_notes.PullRequest(
        number=number, title=title, author="ada", labels=frozenset(labels), files=files
    )


def test_pull_request_numbers_come_from_squash_subjects_oldest_first(release_notes):
    subjects = ["Fix the judge (#12)", "Bump a pin directly on main", "Add a set (#9)"]

    assert release_notes.pull_request_numbers(subjects) == [9, 12]


def test_notes_without_an_earlier_tag_ask_for_since(release_notes, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for command in (
        ["git", "init", "--quiet"],
        [
            "git",
            "-c",
            "user.name=Ada",
            "-c",
            "user.email=ada@example.test",
            "commit",
            "--quiet",
            "--allow-empty",
            "--message",
            "First",
        ],
    ):
        subprocess.run(command, check=True)

    with pytest.raises(SystemExit, match="Pass --since"):
        release_notes.notes("owner/repo", target="HEAD", tag="v0.1.0", since=None)


def test_notes_nest_categories_under_packages(release_notes):
    notes = release_notes.render_notes(
        [
            pull_request(
                release_notes,
                1,
                "bug",
                files=("src/yasuki_core/search/compile_sql.py", "src/yasuki_web/cards.py"),
                title="Fix search",
            ),
            pull_request(release_notes, 2, "new-feature", files=("Dockerfile",), title="Add chat"),
            pull_request(release_notes, 3, "no-release-notes", files=("src/yasuki_gui/app.py",)),
            pull_request(
                release_notes, 4, files=(".github/workflows/ci.yml",), title="Pin an action"
            ),
        ],
        compare_url="https://example.test/compare",
    )

    assert notes == (
        "# yasuki_core\n\n"
        "## Bugfixes\n- Fix search (#1) @ada\n\n"
        "# yasuki_web\n\n"
        "## New Features\n- Add chat (#2) @ada\n\n"
        "## Bugfixes\n- Fix search (#1) @ada\n\n"
        "# Other\n\n"
        "## Maintenance\n- Pin an action (#4) @ada\n\n"
        "**Full Changelog**: https://example.test/compare\n"
    )


def test_packages_touched_matches_directories_by_prefix_and_files_exactly(release_notes):
    files = ("src/yasuki_webhooks/x.py", "docs/Dockerfile.md", "src/yasuki_gui/app.py")

    assert release_notes.packages_touched(files) == ["yasuki_gui"]


def test_discord_messages_stay_under_the_limit_and_break_between_lines(release_notes):
    body = "\n".join(f"- change number {index}" for index in range(300))

    messages = release_notes.discord_messages("v1.0.0", "https://example.test", body)

    assert len(messages) > 1
    assert all(len(message) <= release_notes.DISCORD_MESSAGE_LIMIT for message in messages)
    assert "\n".join(messages).splitlines()[1:] == body.splitlines()


def test_announce_posts_as_a_discord_bot_without_link_previews_or_pings(release_notes, monkeypatch):
    payloads = []
    user_agents = []

    def urlopen(request, timeout):
        payloads.append(json.loads(request.data))
        user_agents.append(request.get_header("User-agent"))
        return io.BytesIO()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    release_notes.announce("https://discord.test/hook", "v1.0.0", "https://example.test", "- one")

    assert payloads == [
        {
            "content": "**v1.0.0** https://example.test\n- one",
            "allowed_mentions": {"parse": []},
            "flags": 4,
        }
    ]
    assert user_agents[0].startswith("DiscordBot (https://")


def test_announce_waits_out_a_rate_limit_and_resends(release_notes, monkeypatch):
    posted = []
    waits = []

    def urlopen(request, timeout):
        if not posted:
            posted.append(None)
            raise urllib.error.HTTPError(
                request.full_url, 429, "Too Many Requests", {"Retry-After": "0.5"}, None
            )
        posted.append(json.loads(request.data)["content"])
        return io.BytesIO()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", waits.append)

    release_notes.announce("https://discord.test/hook", "v1.0.0", "https://example.test", "- one")

    assert waits == [0.5]
    assert posted[1:] == ["**v1.0.0** https://example.test\n- one"]


def test_announce_gives_up_after_repeated_rate_limits(release_notes, monkeypatch):
    attempts = []

    def urlopen(request, timeout):
        attempts.append(request)
        raise urllib.error.HTTPError(
            request.full_url, 429, "Too Many Requests", {"Retry-After": "0"}, None
        )

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)

    with pytest.raises(urllib.error.HTTPError):
        release_notes.announce("https://discord.test/hook", "v1.0.0", "https://example.test", "")

    assert len(attempts) == release_notes.DISCORD_POST_ATTEMPTS


def test_announce_fails_at_once_on_an_error_other_than_a_rate_limit(release_notes, monkeypatch):
    waits = []

    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Unknown Webhook", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", waits.append)

    with pytest.raises(urllib.error.HTTPError):
        release_notes.announce("https://discord.test/hook", "v1.0.0", "https://example.test", "")

    assert waits == []


def test_announce_waits_a_second_on_a_rate_limit_without_retry_after(release_notes, monkeypatch):
    waits = []

    def urlopen(request, timeout):
        if not waits:
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
        return io.BytesIO()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", waits.append)

    release_notes.announce("https://discord.test/hook", "v1.0.0", "https://example.test", "")

    assert waits == [1.0]
