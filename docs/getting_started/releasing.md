# Releasing

The project ships as one package with one version, tagged `vMAJOR.MINOR.PATCH`. A release is the
only thing that deploys the site: Railway builds and deploys the `production` branch, and nothing
but a published release moves that branch.

## Setup

The workflow needs two repository secrets. `PRODUCTION_DEPLOY_KEY` is the private half of a deploy
key with write access, which the workflow uses to move `production`. `DISCORD_CHANGELOG_WEBHOOK`
is the URL of a webhook on the Discord changelog channel. Railway's service must take its deploys
from the `production` branch.

## Cutting a release

1. Run the **Release** workflow from the Actions tab with the new version, without the `v`. It
   collects the PRs merged since the last tag and creates a draft release with their notes.
2. Edit the draft on GitHub if the notes need it.
3. Publish the draft. Publishing creates the tag, fast-forwards `production` to it, and posts the
   notes to the Discord changelog channel.

The first release has no earlier tag to collect from, so give the workflow's `since` input a ref to
start at.

## How the notes are laid out

The notes have one top-level heading per package and one subheading per category. The package comes
from the files a PR changed, read when the notes are written: `src/yasuki_core/` is `yasuki_core`,
and so on for `yasuki_web`, `yasuki_gui` and `yasuki_skills`, with the Docker and Railway files
counted as `yasuki_web` (`PACKAGE_PATHS` in `.github/scripts/release_notes.py`). A PR touching two
packages is listed under both, and a PR touching none is listed under Other.

The category comes from labels applied by hand: `major` for Major Changes, `enhancement` for New
Features, `bug` for Bugfixes and `documentation` for Documentation. Everything else is Maintenance.
`no-release-notes` leaves a PR out of the notes.

## What a deploy does

The container checks the card database before the server starts and rebuilds it only when the card
data or the installer changed since the last rebuild (see {doc}`../design/database`). Railway sends
traffic to the new deployment once `/ready` answers, and keeps the old deployment serving until
then. A failed rebuild fails the deploy and rolls back, so the old deployment keeps serving the old
cards.

A rebuild pauses the old deployment's card reads while it inserts the new rows: about 5 seconds
locally, longer on Railway. The rows are built before the rebuild takes its locks, so only the
inserts count. A read that waits more than 30 seconds fails with a statement timeout.

The rebuild commits before the new server starts, so until `/ready` answers, the old deployment
reads tables built from the new `schema.sql`. If the new deployment then never becomes ready, the
old one keeps serving against that schema. Keep schema changes additive, so the previous release
can still read what the next one writes.

Rooms and games in progress live in the server's memory, so a deploy ends them.

To roll back, redeploy an earlier deployment from the Railway dashboard. `production` only
fast-forwards, so the next release moves it past the bad one.
