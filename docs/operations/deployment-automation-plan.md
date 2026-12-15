# Deployment automation plan

**Status (2026-12-10): proposed, not started.** Production is still deployed
by hand from `master` (pull on the VM, restart the `web` container). Nothing
in this document changes that until a step is explicitly taken up.
Tracked in GitHub issue #94.

ALEdb moves from manual pull-and-restart on the VM to checked, repeatable
deploys in four steps, each useful on its own. A parallel rebuild track makes
the VM reproducible from nothing, for handover and recovery.

This plan builds on [github-ci-cd-roadmap.md](github-ci-cd-roadmap.md) and
[deployment-review.md](deployment-review.md) (both April 2026). Where they
differ, this document is the current one; the differences are listed under
[Changes from the April roadmap](#changes-from-the-april-roadmap).

## Overview

| Step | What it gives | Effort | Risk to production |
|---|---|---|---|
| 1. CI checks on every pull request | A broken build, a missing migration or a failing home page is caught before merge | About 1 day | None; no access to the VM or database |
| 2. One deploy script on the VM | One repeatable command replaces the manual pull and restart, and records which commit is live | About half a day | Low |
| 3. Deploy triggered by a GitHub release | Publishing a release deploys it; no SSH session needed | About 1 day | Medium |
| 4. Image-based deploys | Production runs a tagged image, so a rollback is "run the previous tag" | 3 to 5 days | Highest |
| Rebuild track: the VM from nothing | A script turns a fresh VM into a working ALEdb, proven by a rehearsal | About 4 days, plus 1 to 2 optional | None; rehearsed on a throwaway VM |

Recommended order: step 1, step 2, the rebuild track, step 3, then step 4.
Steps 1 and 2 should run for two to three weeks before step 3 lets GitHub
cause a change on production, and the rebuild track fits in that gap. Its
rehearsal VM is also the safe place to try step 3 first.

Each step can be the last one: stopping after any of them leaves the site in
a better state than before.

## Before starting: GitHub settings

The repository is public, so anyone can open a pull request and read every
workflow log. The settings below are the target state; each needs a
repository admin, and the 2FA one needs an organisation owner.

Before step 1:

- [ ] Default workflow token is read-only and may not approve pull requests
      (Settings > Actions > General > Workflow permissions).
- [ ] Workflows from fork pull requests need approval for all external
      contributors (Settings > Actions > General).
- [ ] Allowed actions are limited to GitHub-authored actions plus a named
      allow-list (Settings > Actions > General > Actions permissions).
- [ ] `master` is covered by an enabled ruleset: no deletion, no force push,
      pull request required, status checks required (Settings > Rules).
- [ ] Secret scanning and push protection are enabled (Settings > Code
      security). Push protection refuses a push that contains a recognised
      credential; the gitleaks workflow only reports after the fact.
- [ ] Dependabot security updates are enabled.

Requiring a pull request on `master` ends direct pushes to it, which changes
the daily habit and should be agreed with everyone who commits.

Before step 3, because from then on the ability to publish a release is the
ability to run code on the production VM:

- [ ] Write access is limited to people who actively commit.
- [ ] Two-factor authentication is required for the organisation.
- [ ] A `CODEOWNERS` file names the reviewers for `.github/workflows/` and
      the deploy script, and code-owner review is required on `master`.
- [ ] A tag ruleset limits who may create `v*` release tags to a small,
      named deploy group.

Rules for every workflow in this repository:

- Use the `pull_request` trigger. Never `pull_request_target`, which runs
  fork code with the repository's token and secrets.
- Declare `permissions: contents: read` unless a job needs more.
- No production secret in GitHub Actions. Steps 1 to 3 need none.
- Logs are public: dummy settings hold fake values only, and test data is
  synthetic, with no private experiment details.
- No self-hosted runner on the production VM.

## Step 1: CI checks on every pull request

A new file, `.github/workflows/ci.yml`, makes GitHub run a set of checks on a
temporary machine for every pull request and every push to `master`. Nothing
is deployed and no secret is used.

| Check | What it catches | Blocks merge |
|---|---|---|
| `docker build .` | A dependency that no longer installs, or a broken Dockerfile | Yes |
| `manage.py check` | Broken imports, URL routes or model definitions | Yes |
| `makemigrations --check` | A model change without its migration file | Yes |
| Smoke tests (new, about 20 lines) | The app fails to start, or home, search or the project list do not return 200 | Yes |
| Existing test suite | Regressions in tested code | No, until its known failures are fixed or skipped |

Work needed beyond writing the file:

- **Database:** the checks use an empty MySQL container on the temporary
  machine, never the production server.
- **Settings:** a dummy env file stands in for `.docker/one.env`, and
  settings that assume the VM, such as `/data/aledata`, must tolerate being
  absent.
- **Migrations not in git:** some initial migration files are gitignored, so
  a clean checkout may not be able to build the schema. This is the least
  certain part of the estimate.
- **Submodule:** the checkout also fetches `builder/gdparse`.

Done when: a pull request that breaks the home page shows a red check and
cannot be merged.

## Step 2: one deploy script on the VM

A script in the repository, `scripts/deploy.sh <tag>`, performs the whole
deploy the same way every time and leaves a record. It is still started by a
person on the VM.

1. Stop if the checkout on the VM is off-release (see below), so hand edits
   on the server are never silently overwritten.
2. Fetch the requested tag over HTTPS. The repository is public, so this
   needs no credentials.
3. Check out the tag and update the `builder/gdparse` submodule.
4. List pending database migrations and stop for confirmation if there are
   any. Migrations are never applied unattended.
5. Restart the `web` container, or rebuild it when `requirements.txt` or the
   Dockerfile changed.
6. Request the home page until it returns 200, with a time limit.
7. On failure, check out the previous commit, restart, and report the
   rollback.
8. Append date, commit, operator and result to a deploy log outside the
   repository.

The site is unavailable for a few seconds during the restart, as it is today.
The script comes with a short runbook covering deploy, rollback and what to
do when a step stops.

Done when: three consecutive real deploys have gone through the script with
no manual step.

### Quick fixes made directly on the VM

The production checkout is also where quick fixes are made and tried,
sometimes on a feature branch with a service reload. The script supports that
habit and keeps it visible.

- **Off-release state:** the checkout counts as off-release when it has
  uncommitted changes or is not on a release tag.
- **Manual run:** the script reports the state and stops unless explicitly
  told to proceed, so a fix in progress is never overwritten.
- **Getting back:** a hotfix is finished by commit, pull request and release;
  deploying that release returns production to a release tag.
- **Visibility:** the weekly traffic report raises a `production off-release`
  flag with the number of days, so the state does not persist unnoticed.

## Step 3: deploy triggered by a GitHub release

A timer on the VM checks GitHub every five minutes for a new published
release and, when it finds one, runs the step 2 script for that tag. GitHub
holds no credential for the VM; the VM only reads public information and
decides for itself.

Safeguards built into the timer job:

- **Releases only:** a merge to `master` never deploys by itself; someone
  must publish a release.
- **Tag must be on `master`:** a tag pointing at any other commit is ignored.
- **Pauses while off-release:** when the production checkout has uncommitted
  changes or sits on a feature branch, the timer deploys nothing and waits.
- **Migrations pause the deploy:** a release with pending migrations waits
  for a person to run the script by hand.
- **Kill switch:** a file on the VM disables automatic deploys without
  touching GitHub.
- **Failure handling:** a failed deploy rolls back, is written to the deploy
  log, and is raised as a flag in the weekly traffic report.
- **Recorded host change:** the timer unit is mirrored under `ops/host/` and
  entered in [host-changelog.md](host-changelog.md).

| Alternative | Why not |
|---|---|
| Self-hosted Actions runner on the VM | On a public repository, a fork pull request could execute code on the production machine |
| Actions connects to the VM over SSH | The VM must accept SSH from GitHub's runners, and a production key is stored in GitHub |
| A new VM per deploy | The VM carries mounts, TLS, DNS and host configuration besides the code; see the rebuild track |
| Watchtower | Works only with image-based deploys, so it depends on step 4 |

Done when: publishing a release results in the new commit being live within
ten minutes, with a log entry, and a deliberately broken release rolls itself
back.

## Step 4: image-based deploys

CI builds a Docker image on every merge to `master`, tags it with the commit
hash and pushes it to GitHub's container registry. Production then runs that
image, not the git checkout, and the deploy script changes to "pull the tag,
start it". This step is optional and is best decided after steps 1 to 3 have
run for a while.

What it adds over step 3: the exact code and dependencies in production are
identified by one tag, and a rollback restores both at once.

| Today | Needed |
|---|---|
| The compose file mounts the source tree over the image (`.:/app`), so the Dockerfile is never exercised in production | The mount is removed and the image is the only source of code |
| Some initial migration files are gitignored | Every migration is committed, so a clean build has the full set |
| Logs, `tmp`, collected static files and the env file live inside the checkout | Each moves to its own volume or path outside the image |
| A personal `.ssh` directory is mounted into the container for pipeline upload | A dedicated key or a different upload path |
| `builder/gdparse` is a submodule | The image build fetches it |

The working habit changes too: a template or Python edit made directly on the
server no longer takes effect, because the container does not read the
checkout.

Done when: production has run from a tagged image for two weeks and one
rollback to a previous tag has been rehearsed.

## Rebuild track: the VM from nothing

A script turns a fresh Ubuntu VM into a working ALEdb, and a rehearsal on a
throwaway VM proves it. Three reasons make this a high priority: a successor
can take the project over from documents and scripts, not from one hand-built
machine; a lost VM can be replaced in hours; and writing it is the most
direct way to learn what the service depends on.

### What the VM carries

| Item | Where it is defined today | For the rebuild |
|---|---|---|
| Application code | Git | Checked out at a release tag by the step 2 script |
| nginx, logrotate, journald and cron configuration | Mirrored under `ops/host/` | Copied into place by the script |
| Docker, Compose, nginx, certbot, blobfuse | Installed by hand; versions not recorded in the repository | Installed by the script at stated versions |
| `/data` blob mount | Set up by hand (see [data_disk_migration.md](data_disk_migration.md)) | Mounted by the script and set to return after a reboot |
| TLS certificate | Let's Encrypt through certbot (see [domain-and-dns.md](domain-and-dns.md)) | Issued again on the new VM once DNS points to it |
| Secrets: the env file and the blob storage credentials | On the VM | A second home outside the VM, read by the script |
| Uploads in `/srv/alelog/uploads` | On the VM disk | A scheduled copy to blob storage, restored by the script |
| Database | Azure managed MySQL, off the VM | Unchanged; its firewall may need to admit the new VM |
| Azure resources: VM size, disk, network rules, public address | Created in the portal | Written down in stage A, defined as code in stage D |

The secrets and the uploads need a home besides this VM. Closing those two
gaps is part of stage A and is worth doing even if the rest waits.

### Stages

| Stage | Output | Effort |
|---|---|---|
| A. Inventory | One runbook listing every item above with exact versions and commands; uploads copy and secrets second home in place | 1 day |
| B. Provisioning script | A script in the repository that takes a fresh Ubuntu VM to a serving site and is safe to run twice | 2 days |
| C. Rehearsal | A throwaway Azure VM built by the script, checked, then deleted; time to rebuild recorded | 1 day |
| D. Azure resources as code | A Bicep or Terraform file for the VM, disk, network rules and address | 1 to 2 days, optional |

- **Plain shell for stage B:** a successor can read it without learning a new
  tool, and it reuses the files already under `ops/host/`.
- **The rebuild is also an upgrade:** the script targets a current Ubuntu LTS
  and blobfuse2, so the rehearsal tests the application on both before the
  production VM has to move.
- **Rehearsal must not touch live data:** the rehearsal VM uses a restored
  copy of the database or a read-only account, mounts blob storage read-only,
  and is reached by address, not through public DNS.
- **No secrets in the repository:** the script names where secrets are
  fetched from and contains none.

Done when: someone who has never logged in to the current VM follows the
runbook and has a serving copy within half a day.

## Possible later route: a separate development checkout

A second clone on the same VM, running in its own container on a
localhost-only port and reached through an SSH tunnel, would separate trying
things out from serving the site. The production directory would then change
only through a deploy, and the off-release pause in steps 2 and 3 would
rarely trigger.

- **Cost:** memory for a second container, and a second env file to maintain.
- **Main risk:** it talks to the production database unless given a copy, so
  a bug in unfinished code could write to live data.
- **When to take it up:** when the `production off-release` flag becomes
  frequent, or before step 4, which ends editing on the production checkout.
- **Alternative home:** a small staging VM built by the rebuild track's
  script gives the same separation without sharing the production machine.

## Open decisions

- [ ] Who changes the GitHub settings, and confirmation that two-factor
      authentication is required for the organisation.
- [ ] Whether `master` accepts pull requests only, with or without a bypass
      for admins.
- [ ] Why some initial migration files are gitignored, and whether they can
      be committed. Step 1's smoke tests and step 4 both depend on the answer.
- [ ] Who is in the deploy group that may publish releases (step 3).
- [ ] How releases are named, for example `v2026.12.1`.
- [ ] Whether step 4 is in scope or revisited after step 3.
- [ ] Where the second copy of the secrets lives, for example Azure Key Vault
      (rebuild track, stage A).
- [ ] Approval for a throwaway Azure VM for the rehearsal, a few hours of
      compute (stage C).
- [ ] Whether the rehearsal uses a restored database copy or a read-only
      account.
- [ ] Bicep or Terraform for stage D, or leave stage D out.

## Changes from the April roadmap

- **Deploy trigger:** a timer on the VM that follows GitHub releases, in
  place of Watchtower. Watchtower needs image-based deploys, which are now
  the last step, not a prerequisite.
- **Order:** a scripted deploy from the git checkout (step 2) comes before
  image builds, so the gain in repeatability does not wait for the
  refactoring that images need.
- **Working on the VM:** the off-release pause accepts quick fixes on the
  production checkout instead of forbidding them.
- **Rebuild from nothing:** promoted from "later, with Terraform" to a
  parallel track with a shell script first and infrastructure-as-code as an
  optional last stage.
- **Staging VM:** no longer its own stage; the rebuild track's rehearsal VM
  covers the same need when wanted.
