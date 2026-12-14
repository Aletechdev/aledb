# ALEdb Project Notes

## Git
- Remote is SSH (`git@github.com:Aletechdev/aledb.git`) — switched from HTTPS at some point on 2026-06-04 or earlier
- `git fetch`, `pull` and `push` work from the user's terminal and, since 2026-12-14, from a Claude Code session in this checkout. Two things make that work:
  - Host key: `~/.ssh/known_hosts` (root-owned) has no `github.com` entry, so GitHub's host keys are in `~/.ssh/known_hosts_github` and this checkout's `.git/config` has `core.sshCommand = ssh -o 'UserKnownHostsFile=~/.ssh/known_hosts_github ~/.ssh/known_hosts'`. That setting is local to this checkout and is lost on a fresh clone. "Host key verification failed" means it is missing; see `docs/operations/host-changelog.md`, 2026-12-14.
  - Login: the SSH agent that VS Code forwards from the user's computer. No key on this VM opens GitHub (the old `~/.ssh/id_ed25519` was removed from the GitHub account on 2026-12-14). So git over SSH works only while the user is connected; "Permission denied (publickey)" means no agent is forwarded, and nothing unattended (cron) can fetch or push.
- Ask before pushing from a session. `gh` (HTTPS token) keeps working for pull requests, issues and `gh api` either way.
- The previous HTTPS-era note said "do not switch to SSH — may affect other users on this server"; the switch happened anyway and prod git operations are working. If anyone else on the server pushes/pulls and hits issues, the fallback is `git -C /var/www/aledb remote set-url origin https://github.com/Aletechdev/aledb.git`

## Weekly traffic report
- `scripts/weekly_traffic_report.py` runs from `/etc/cron.d/aledb-traffic-report` every Monday 07:00 UTC and writes `/data/ops_audit/traffic/<YYYY-Www>.md` (+ `.json`, `LATEST.md`, `cron.log`). File-only; no email.
- A SessionStart hook (`.claude/settings.local.json`, server-local) prints the latest report's `**Flags:**` line. **At the start of a session, read that line.** If it is anything other than `none`, open `LATEST.md`, check the Health and Heaviest-addresses sections, and tell the user what the irregular pattern is and whether it threatens the service (5xx share, OOM kill, a single address above 100k requests, port 8000 exposed, low disk). Also flag it if the `last run` date is more than 8 days old — that means the cron job stopped.
- The report is private ops data (contains visitor IPs). Never paste it into the public repo or a GitHub issue; aggregate numbers only.
- Traffic context: ~85 % of requests are crawlers and a rotating-proxy scraper; genuine human visitors are 20–75 addresses/day. A jump in raw request counts is not, by itself, a usage increase. See GitHub issue #84.

## Host-side changes (outside git)
- Anything changed on the host itself (nginx, logrotate, journald, cron, packages) is recorded in `docs/operations/host-changelog.md`, and the config files are mirrored under `ops/host/` (same path layout as `/etc`). Rule: edit the repo copy, copy it to the live path, add a changelog line, commit both. The weekly traffic report flags `host config drift` when a live file stops matching its repo copy.

## Key References
- Export architecture: see `docs/export-architecture.md`
- Home page performance: see `docs/home-page-performance.md`
- Domain, DNS and TLS (how aledb.org reaches the VM, renewals): see `docs/operations/domain-and-dns.md`
- Azure Batch cost guards, why a run stopped, what is left after a run: see `docs/operations/batch-cost-guards.md`
- Docker setup: container `aledb-web`, `/data/aledata` mounted at same path, `/data/export` is NOT mounted
- Template AND Python changes need a restart: `sudo docker-compose -f docker-compose-prod-asgi-host-nginx.yml restart web`. Django 5 with `DEBUG=0` uses the cached template loader, so the running daphne process keeps serving the old template until restarted (confirmed 2026-10-16). A fresh `manage.py shell` process renders the new template, so an in-process test-client check does NOT prove the live site has picked it up. Restarts are run by the user.
