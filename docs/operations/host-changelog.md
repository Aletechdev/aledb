# Host changelog

Changes made on the production host that are **not** visible in git: system
configuration, cron jobs, packages, one-off commands. Newest first. Each entry
says what changed, where, why, and how to verify or undo it. Repo copies of the
configuration files live under `ops/host/` (see its README for the working rule).

Do not record secrets here. Paths and settings are fine; passwords, keys and
tokens are not.

## 2026-12-15

- **Batch pools no longer expose SSH.** Code change in git (`68c57f92`, issue 101): the pool
  definition denies port 22 from the internet. Listed here because it took effect only with
  the restart of the web container at 10:50 UTC (`docker-compose ... restart web`). Reason:
  with `azure-batch` 14, Batch gave the SSH port of every node a public address, and the SSH
  server answered from outside. Pools of runs submitted before the restart keep the open port
  until they are deleted. Undo: revert the commit and restart the web container.
- **Test of the rule on three nodes.** Run 368, three samples on three `Standard_E2ds_v5`
  nodes, input folder `ZL_test_multinode` (three copies of the `ZL_test` sample under different
  isolate numbers; kept for later multi-node tests): the Batch service accepted the pool; the
  SSH port of each node timed out from this server, during boot and while the samples ran;
  each node booted once, within a minute of its allocation, and ran one sample (no retry or
  requeue); the three samples took 12.3 to 12.7 minutes; calls identical to run 352 for each
  (`scripts/compare_pipeline_outputs.py`, 12 `.gd` files, with the isolate number in the file
  paths mapped); the pool was at 0 nodes about 6 minutes after the last sample ended; pool and
  job were then deleted. This is also the first run with more than one node on image 2.6.5.
  The run was submitted from a shell in the web container with the function the Pipeline page
  calls, not through the page's form. Not covered: the SSH check from a network outside
  Azure, a pool above 100 nodes (the front-end port range is 2000 ports, see
  `pool_network_configuration()`), the sizes `E4ds_v5` and `E8ds_v5`, and the upload of
  results into ALEdb.

## 2026-12-14

- **Batch pool VM image 2.6.4 → 2.6.5.** `AZURE_VIRTUAL_MACHINE_ID` in `.docker/one.env`
  (git-ignored) now ends in `versions/2.6.5`; the web container was recreated to pick it up
  (issue 98). Reason: on 2.6.4 every fresh node installed about 200 Ubuntu updates in its first
  10 to 25 minutes, which restarted the Batch agent and, through the pool's start task, a sample
  that was already running. 2.6.5 is 2.6.4 with those updates installed and the automatic
  updates off. The version number on that line is the only change in the file. Pools of runs
  submitted before the change keep 2.6.4.
  Verify: `sudo docker exec aledb-web printenv AZURE_VIRTUAL_MACHINE_ID`.
  Undo: set the line back to `versions/2.6.4` and recreate the container.
- **Test of 2.6.5 through the Pipeline page.** Run 367, one sample on one `Standard_E2ds_v5`
  node, input folder `ZL_test`: the pool had image 2.6.5; the sample started 4.0 minutes after
  the pool was created and ran once (start task once, no retry or requeue, node booted once);
  pipeline time 12 min 33 s; calls identical to run 352 on 2.6.2
  (`scripts/compare_pipeline_outputs.py`, 12 `.gd` files); the pool was at 0 nodes 6 minutes
  after the sample ended. Not covered: more than one node in a run started from the page (the
  image was built and tested on two nodes), the sizes `E4ds_v5` and `E8ds_v5`, and the upload
  of results into ALEdb. Look at the nodes of the next real run: each should have a last boot
  time within a minute or two of its allocation, and one task run per sample.
- **The other places that name the image, same day.** The switch to 2.6.5 is complete:
  - `batch-amp` (command-line tool) names 2.6.5 from version 1.1.2 (`Aletechdev/batch-amp`
    pull request 16). Tested with the tool: one `ZL_test` sample, pool image 2.6.5, exit 0,
    calls identical to run 352.
  - Image gallery `ensembleamp`, image `eAMP_Ubuntu24.04_open`: 2.6.5 is no longer excluded
    from "latest", so "latest" is 2.6.5; 2.6.4 is now excluded from "latest" and stays in the
    gallery as the version to go back to; 2.6.2 has been removed. The gallery now holds 2.6.1,
    2.6.4 and 2.6.5. Neither the web app nor `batch-amp` uses "latest": both name the version.
  - Because 2.6.2 is gone, the undo step of the 2026-11-30 entry below (back to
    `versions/2.6.2`) no longer works. The version to go back to is 2.6.4.
  - Verify the gallery: Azure portal → Azure compute gallery `ensembleamp` →
    `eAMP_Ubuntu24.04_open` → Versions. `az` is not installed on this server.
- **How the container was recreated.** As on 2026-11-30, with `docker-compose` (v1) for every
  step. In the `aledb` tmux session: Ctrl-C on the running `docker-compose up`, then
  `sudo docker-compose -f docker-compose-prod-asgi-host-nginx.yml down`, then
  `sudo docker-compose -f docker-compose-prod-asgi-host-nginx.yml up --build`, then detach from
  tmux. The site answered 502 for about a minute and a half (14:33:39 to 14:35:14 UTC). `down`
  also recreates the Redis container. Checked afterwards: the secret key is unchanged (nobody
  logged out), port 8000 is bound to `127.0.0.1`, one `docker-compose up` only.
- **git over SSH from `/var/www/aledb` no longer needs a `github.com` line in `~/.ssh/known_hosts`.**
  That file is owned by root and has no entry for GitHub, so `git fetch` failed with "Host key
  verification failed" in any shell that did not get the host key another way. New file
  `/home/aleadmin/.ssh/known_hosts_github` holds GitHub's three public host keys, taken from
  `gh api meta` (HTTPS), and the checkout's `.git/config` has
  `core.sshCommand = ssh -o 'UserKnownHostsFile=~/.ssh/known_hosts_github ~/.ssh/known_hosts'`.
  Only this checkout is affected. Verify: `git -C /var/www/aledb ls-remote --heads origin master`;
  the fingerprints from `ssh-keygen -lf ~/.ssh/known_hosts_github` are the ones GitHub publishes
  in its documentation. Undo: `git -C /var/www/aledb config --unset core.sshCommand` and delete
  the file. If GitHub changes a host key, write the file again from `gh api meta`.
- **The VM's own SSH key no longer opens GitHub.** `/home/aleadmin/.ssh/id_ed25519` (from
  2025-05-26, no passphrase) was registered on a personal GitHub account and was removed from
  that account. The file is still on disk. git over SSH now authenticates only through the SSH
  agent a user forwards from their own computer, so it works only while that user is connected
  and nothing unattended can fetch or push. Verify: `ssh -o IdentityAgent=none -T git@github.com`
  answers "Permission denied (publickey)". If unattended access is needed later, add a deploy
  key to the repository; do not put an account key on the VM again.

## 2026-11-30

- **Batch pool VM image 2.6.2 → 2.6.4.** `AZURE_VIRTUAL_MACHINE_ID` in `.docker/one.env`
  (git-ignored) now ends in `versions/2.6.4`; the web container was recreated to pick it up.
  Reason: 2.6.4 is 2.6.2 with the eMudhra / emSign root certificates removed from the trust
  store. Do not use 2.6.3. The version number on that line is the only change in the file.
  Verify: `sudo docker exec aledb-web printenv AZURE_VIRTUAL_MACHINE_ID`. Pipeline run 362 on
  2.6.4 gave the same calls as run 352 on 2.6.2 (`scripts/compare_pipeline_outputs.py`).
  Undo: set the line back to `versions/2.6.2` and recreate the container.
- **How the container was recreated.** A restart does not re-read the env file. In the `aledb`
  tmux session: Ctrl-C on the running `docker-compose up`, then `docker compose down`, then
  `sudo docker-compose -f docker-compose-prod-asgi-host-nginx.yml up --build`. Without the
  `down`, the build failed. Check afterwards that the secret key is unchanged (nobody logged
  out); it was.
- **Stale `docker-compose up` removed.** A second `docker-compose up` from 2026-02-05 was
  suspended (Ctrl-Z) in the same tmux pane. It was ended with `sudo kill -9 <pids>` before the
  recreate. A plain `kill`, `fg` + Ctrl-C, or closing the pane would have made it stop the
  running containers. Verify: `pgrep -af docker-compose` shows one `up` only.

## 2026-09-28

- **Weekly traffic report scheduled.** New `/etc/cron.d/aledb-traffic-report`
  runs `scripts/weekly_traffic_report.py` as root every Monday 07:00 UTC and
  writes to `/data/ops_audit/traffic/`. Repo copy: `ops/host/etc/cron.d/`.
  Verify: `cat /etc/cron.d/aledb-traffic-report`; `tail /data/ops_audit/traffic/cron.log`.
  Undo: delete the cron file.
- **Vendored geo lookup package.** `pip install --target scripts/_vendor geoip2fast`
  (git-ignored). Needed by the report; bundles offline country + ASN data.
  Undo: `rm -rf scripts/_vendor`.
- **Claude Code SessionStart hook.** `.claude/settings.local.json` (git-ignored,
  server-local) prints the latest report's Flags line at session start. What to
  do with it is in `CLAUDE.md` § Weekly traffic report.
- **journald retention pinned.** New drop-in `/etc/systemd/journald.conf.d/aledb.conf`
  with `SystemMaxUse=4G` and `MaxRetentionSec=2month`; `systemctl restart systemd-journald`.
  Before: defaults only (10 % of disk capped at 4 GB, no age limit). Repo copy:
  `ops/host/etc/systemd/journald.conf.d/`. Verify: `journalctl --disk-usage`.
- **nginx log retention 14 → 60 days.** `/etc/logrotate.d/nginx`: `rotate 14` → `rotate 60`.
  Reason: only two weeks of visitor addresses survived, which made the Aug 28 – Sep 13
  traffic question unanswerable (GitHub #84). ~10 MB/day compressed. Repo copy:
  `ops/host/etc/logrotate.d/nginx`.
- **daphne bound to localhost.** Compose change (in git, `a8837a8f`) applied with
  `docker compose ... up -d web`; container recreated 09:58 UTC. Host effect:
  `ss -ltn` shows `127.0.0.1:8000` instead of `0.0.0.0:8000`.
- **Django log retention 5 → 9 weekly backups.** In git (`a8837a8f`); listed here
  because it only took effect with the container recreate above.

## 2026-09-22

- **nginx site config rewritten.** `/etc/nginx/sites-available/default` replaced;
  previous version kept as `default.bak-2026-09-22` (dated 2025-05-28). Changes:
  `X-Forwarded-For` now set to `$remote_addr` (overwrite, not append) so a client
  cannot spoof its address; comments explaining the header handling. Repo copy:
  `ops/host/etc/nginx/sites-available/default`.
- **Container recreated with `--proxy-headers` and journald logging.** Compose change
  in git (`f0d329d6`). From this point the Django logs and the journal record real
  client addresses; before it every request was logged as `172.18.0.1`.
- **Search memory fix deployed** (`2ed00abf`) after the 2026-09-21 outage
  (daphne OOM-killed at 27 GB; ~24 h of 502s). Write-up: `docs/search-performance.md`.

## 2025-05-28

- **nginx site config** last modified before the 2026-09-22 rewrite (date from the
  backup file's mtime; content in `default.bak-2026-09-22` on the host). Details of
  that change were not recorded.
