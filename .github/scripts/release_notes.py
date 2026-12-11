import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# A path names a file, and a path ending in / names everything under that directory. The web
# package owns the files that build and deploy its image.
PACKAGE_PATHS = {
    "yasuki_core": ("src/yasuki_core/",),
    "yasuki_web": ("src/yasuki_web/", "Dockerfile", "docker-entrypoint.sh", "railway.toml"),
    "yasuki_gui": ("src/yasuki_gui/",),
    "yasuki_skills": ("src/yasuki_skills/",),
}
UNPACKAGED_HEADING = "Other"
CATEGORIES = (
    ("Major Changes", "major"),
    ("New Features", "new-feature"),
    ("Bugfixes", "bug"),
    ("Documentation", "documentation"),
)
MAINTENANCE_HEADING = "Maintenance"
EXCLUDED_LABEL = "no-release-notes"
DISCORD_MESSAGE_LIMIT = 2000
# Discord's SUPPRESS_EMBEDS message flag. Without it every link in the notes gets a preview card.
DISCORD_SUPPRESS_EMBEDS = 1 << 2
# Discord asks every client for a User-Agent of the form "DiscordBot ($url, $versionNumber)".
DISCORD_USER_AGENT = "DiscordBot (https://github.com/jessegrabowski/game_on_yasuki, 1.0)"
DISCORD_POST_ATTEMPTS = 5
DISCORD_TIMEOUT_SECONDS = 30
TOO_MANY_REQUESTS = 429
SQUASH_SUBJECT = re.compile(r"\(#(\d+)\)$")


@dataclass(frozen=True)
class PullRequest:
    number: int
    title: str
    author: str
    labels: frozenset[str]
    files: tuple[str, ...]


def pull_request_numbers(subjects: list[str]) -> list[int]:
    """Read the PR number GitHub appends to a squash merge's subject, oldest first."""
    numbers = [int(match[1]) for subject in subjects if (match := SQUASH_SUBJECT.search(subject))]
    return list(reversed(numbers))


def packages_touched(files: tuple[str, ...]) -> list[str]:
    return [
        package
        for package, paths in PACKAGE_PATHS.items()
        if any(
            file == path or (path.endswith("/") and file.startswith(path))
            for file in files
            for path in paths
        )
    ]


def category_of(labels: frozenset[str]) -> str:
    return next((heading for heading, label in CATEGORIES if label in labels), MAINTENANCE_HEADING)


def render_notes(pull_requests: list[PullRequest], compare_url: str) -> str:
    """
    Lay the release out as one H1 per package and one H2 per category under it.

    A PR touching several packages is listed under each of them, and one touching none under
    ``Other``. A PR labeled ``no-release-notes`` is left out.
    """
    headings = [*PACKAGE_PATHS, UNPACKAGED_HEADING]
    category_order = [heading for heading, _ in CATEGORIES] + [MAINTENANCE_HEADING]
    sections: dict[str, dict[str, list[str]]] = {heading: {} for heading in headings}

    for pull_request in pull_requests:
        if EXCLUDED_LABEL in pull_request.labels:
            continue
        line = f"- {pull_request.title} (#{pull_request.number}) @{pull_request.author}"
        for package in packages_touched(pull_request.files) or [UNPACKAGED_HEADING]:
            sections[package].setdefault(category_of(pull_request.labels), []).append(line)

    blocks = []
    for heading in headings:
        categories = sections[heading]
        if not categories:
            continue
        blocks.append(f"# {heading}")
        for category in category_order:
            if category in categories:
                blocks.append(f"## {category}\n" + "\n".join(categories[category]))

    blocks.append(f"**Full Changelog**: {compare_url}")
    return "\n\n".join(blocks) + "\n"


def discord_messages(title: str, url: str, body: str) -> list[str]:
    """Split a release into messages under Discord's length limit, breaking only between lines."""
    messages = [f"**{title}** {url}"]
    for line in body.splitlines():
        candidate = f"{messages[-1]}\n{line}"
        if len(candidate) <= DISCORD_MESSAGE_LIMIT:
            messages[-1] = candidate
        else:
            messages.append(line[:DISCORD_MESSAGE_LIMIT])
    return messages


def _run(*command: str) -> str:
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout


def _previous_tag(target: str) -> str:
    try:
        return _run("git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", target).strip()
    except subprocess.CalledProcessError:
        sys.exit(f"No v* tag precedes {target}. Pass --since with the ref to collect PRs after.")


def _fetch_pull_request(repository: str, number: int) -> PullRequest:
    data = json.loads(_run("gh", "api", f"repos/{repository}/pulls/{number}"))
    files = _run(
        "gh",
        "api",
        "--paginate",
        f"repos/{repository}/pulls/{number}/files",
        "--jq",
        ".[].filename",
    )
    return PullRequest(
        number=number,
        title=data["title"],
        author=data["user"]["login"],
        labels=frozenset(label["name"] for label in data["labels"]),
        files=tuple(files.splitlines()),
    )


def notes(repository: str, target: str, tag: str, since: str | None) -> str:
    start = _run("git", "rev-parse", "--short", since).strip() if since else _previous_tag(target)
    subjects = _run(
        "git", "log", "--first-parent", "--format=%s", f"{start}..{target}"
    ).splitlines()
    pull_requests = [
        _fetch_pull_request(repository, number) for number in pull_request_numbers(subjects)
    ]
    compare_url = f"https://github.com/{repository}/compare/{start}...{tag}"
    return render_notes(pull_requests, compare_url)


def announce(webhook_url: str, title: str, url: str, body: str) -> None:
    for message in discord_messages(title, url, body):
        request = urllib.request.Request(
            webhook_url,
            data=json.dumps(
                {
                    "content": message,
                    "allowed_mentions": {"parse": []},
                    "flags": DISCORD_SUPPRESS_EMBEDS,
                }
            ).encode(),
            headers={"Content-Type": "application/json", "User-Agent": DISCORD_USER_AGENT},
        )
        _post_waiting_out_rate_limits(request)


def _post_waiting_out_rate_limits(request: urllib.request.Request) -> None:
    for _ in range(DISCORD_POST_ATTEMPTS - 1):
        try:
            urllib.request.urlopen(request, timeout=DISCORD_TIMEOUT_SECONDS).close()
            return
        except urllib.error.HTTPError as error:
            if error.code != TOO_MANY_REQUESTS:
                raise
            time.sleep(float(error.headers.get("Retry-After", 1)))
    urllib.request.urlopen(request, timeout=DISCORD_TIMEOUT_SECONDS).close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Write and announce release notes")
    commands = parser.add_subparsers(dest="command", required=True)

    notes_command = commands.add_parser("notes", help="Print the notes for a release")
    notes_command.add_argument("--repository", required=True)
    notes_command.add_argument("--target", required=True)
    notes_command.add_argument("--tag", required=True, help="The tag the release will create")
    notes_command.add_argument(
        "--since", help="Ref to collect PRs after (default: the last v* tag before target)"
    )

    announce_command = commands.add_parser("announce", help="Post a release to Discord")
    announce_command.add_argument("--title", required=True)
    announce_command.add_argument("--url", required=True)
    announce_command.add_argument("--body-file", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "notes":
        sys.stdout.write(notes(args.repository, args.target, args.tag, args.since))
    else:
        webhook_url = os.environ.get("DISCORD_WEBHOOK_URL")
        if not webhook_url:
            sys.exit("DISCORD_WEBHOOK_URL is empty. Add the DISCORD_CHANGELOG_WEBHOOK secret.")
        announce(
            webhook_url,
            args.title,
            args.url,
            args.body_file.read_text(encoding="utf-8"),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
