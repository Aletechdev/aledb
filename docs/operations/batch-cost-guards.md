# Azure Batch cost guards for web-submitted runs

A run submitted from the Pipeline page creates one Batch pool, one job and one task per
sample. The pool is billed per node for as long as nodes exist, whether or not they do
useful work. Three guards keep a run that goes wrong from holding its nodes indefinitely, and
the pool's autoscale formula keeps a finished pool at 0 nodes. All of it is enforced by Azure
Batch itself, so it holds even if the web server is down.

| Guard | What it stops | Default | Environment override |
|---|---|---|---|
| Task time limit | A sample that hangs and keeps its node | 48 h | `AZURE_BATCH_TASK_MAX_HOURS` |
| Stall rule in the autoscale formula | Nodes that fail their start task, so tasks wait and none ever runs | 60 min | `AZURE_BATCH_POOL_STALL_MINUTES` |
| Job time limit | Anything else: the whole run is ended, started or not | 72 h | `AZURE_BATCH_JOB_MAX_HOURS` |

Overrides go in the web container's env file and need a container restart. They apply to
runs submitted after the restart; existing pools and jobs keep the settings they were
created with.

## How each guard behaves

**Normal run.** For its first 5 minutes the pool asks for one node per sample. After that it
follows the number of waiting or running tasks, up to one node per sample, and scales to 0
within about ten minutes of the last task finishing.

**Finished pool.** The pool stays at 0 nodes. Batch records the task count every 30 seconds and
some of those records go missing now and then; the formula then uses the last count it has,
which is 0 for a finished run. Before 2026-12-10 the formula asked for the starting number of
nodes in that situation, at any age, so pools of finished runs started all their nodes again
on most days (issue 91, case 3: about 3,150 DKK in November 2026). A task resubmitted in the
portal still gets a node: the count goes above 0 and the pool follows it.

**Task time limit.** Batch stops the task and marks it failed. Its `stdout` should still be
uploaded to the output container; this has not been seen on a real run yet. The run page shows
the failure reason. Other samples are unaffected.

**Stall rule.** If tasks have been waiting for the whole stall window and not one has been
running during it, the pool scales to 0. The tasks stay queued and the pool stays at 0, so
the run does not recover by itself: fix the cause (usually the node image or `amp.tar`) and
resubmit under a new run name. The pool also stays at 0 while task counts for the stall window
are missing, so a stalled pool does not start its nodes again. Nodes take 5 to 15 minutes to
become ready in a normal run, so 60 minutes without a single running task means the nodes are not usable.

**Job time limit.** Batch terminates the job and every task still waiting or running. With no
tasks left the pool scales to 0. Set this above the task limit, or it cuts long samples short.
The limit counts from the submission of the run and does not start again when a task is
resubmitted in the portal: a task resubmitted on day 3 is cut off at 72 h, and after that the
job accepts no more work, so submit a new run instead. Every job ends this way 72 h after
submission, also a run that finished normally long before (first seen 2026-12-13); see
"After a run" below for what is left then.

## Are the defaults right?

Reviewed 2026-12-10 against the sample logs in `aledata/output` (`<run>/<sample>_out.txt`; the
last `real` line is the time inside the container): 622 samples of 42 runs, 2026-04-21 to
2026-12-09.

| | Hours |
|---|---|
| Median sample | 0.87 |
| 95 % of samples under | 2.6 |
| Longest sample (`202604_sebb`, 22 samples of 13 to 15 h) | 14.9 |
| Samples over 24 h | none |

A run takes about as long as its slowest sample plus the node start, because the pool has one
node per sample. The first task started 4 to 21 minutes after submission (November 2026).

| Guard | Default | Longest seen | Could be |
|---|---|---|---|
| Task time limit | 48 h | 14.9 h | 24 h |
| Stall rule | 60 min | 21 min to the first task | keep |
| Job time limit | 72 h | about 15 h | 36 h |

The defaults are kept: they are safe for every run so far. They can be tightened to 24 h and
36 h, which halves what a hung run can cost and is still 1.6 times the longest sample. Do that
through the environment, and raise the values again for a project with much larger samples.
Repeat this review when sample sizes change.

The logs cannot show a hang: a hung sample never uploads its log. So this review says how long
healthy samples take, not how often the guards would have fired.

## A run failed: was it a guard?

Start with the run page, then the sample log `aledata/output/<run>/<sample>_out.txt`, then
Batch (portal: Batch account `ale` → Jobs → the run name, and Pools → the run name → Scale).
The job, the pool and the output folder all have the run name.

| What you see | Likely cause | Check | What to do |
|---|---|---|---|
| One sample failed after running about 48 h; the others are fine | Task time limit | The task's start and end time are the limit apart; its failure information names the time limit | Look at the end of the sample log for where it stood. A hang: fix the cause and resubmit the sample. A sample that really needs longer: raise `AZURE_BATCH_TASK_MAX_HOURS` (and the job limit above it), restart the container, resubmit |
| About an hour after submission no sample has started, and the pool has 0 nodes | Stall rule: the nodes never became usable | Pool → Scale: the last evaluation shows `stalled=true`. Once the nodes are gone their errors are too, so to see the cause make a one-node pool with the same image and look at its start task | Fix the cause (usually the node image or `amp.tar`). The run does not recover: delete its pool and job, resubmit under a new run name |
| The run ended about 72 h after submission; samples that were waiting or running are failed | Job time limit | Tasks ended at the moment the job did, 72 h after it was created. The terminate reason `MaxWallClockTimeExpiry` alone does not show it: every job older than 72 h has it, also a run that finished normally | Find out why it took that long first (quota, a few very long samples). Raise `AZURE_BATCH_JOB_MAX_HOURS` only if the run is really that long |
| A sample failed within minutes | Not a guard: the pipeline itself | The sample log: empty or a few lines means it failed before or at the start of `amp.sh` (input files, `amp.tar`, the container) | Fix and resubmit |
| Samples wait about 5 minutes before they start (5 to 20 on a pool created before 2026-12-14, node image 2.6.4) | Normal: node start | — | Nothing |
| A sample starts again from the beginning, once or several times, in the first 10 to 25 minutes of its node; it looks like the node rebooted | Not a guard, and not a reboot or a memory problem: the automatic updates on a fresh node restart the Batch agent, the pool's start task runs again and stops Docker, and with it the running sample (`Aletechdev/aledb-azure-ops` pull request 21, `tasks/2026-12-batch-node-agent-restarts/`) | Pool → Nodes: a last boot time 10 to 25 minutes after the node was allocated, more than one task run and none succeeded. No error, retry or requeue on the task | Nothing: the sample is run again and finishes, up to about 25 minutes later. Only node image 2.6.4 does this. Runs submitted since 2026-12-14 use 2.6.5, which has the updates installed and the automatic updates off (issue 98); if it is seen on such a run, check the pool's image version first |
| A run that finished days ago has nodes, or shows up in the bill | Not a guard: the pool was created before the formula was fixed and still starts nodes when task counts go missing (issue 91, case 3) | Pool → Scale: the formula has no `startingUp`; resize times after the run ended | Delete the pool and job |

From the command line, with the run name as pool and job id:

```bash
az batch account login -g rg-ALEdb -n ale
az batch job show --job-id <run> --query '{state:state, reason:executionInfo.terminateReason}'
az batch task list --job-id <run> --query '[].{id:id, state:state, start:executionInfo.startTime, end:executionInfo.endTime, exit:executionInfo.exitCode, failure:executionInfo.failureInfo}'
az batch pool show --pool-id <run> --query '{nodes:currentDedicatedNodes, target:targetDedicatedNodes, lastEvaluation:autoScaleRun}'
```

## After a run: what is left, and for how long

A finished run leaves its pool and its job in the Batch account. Neither costs anything, and
neither is removed automatically (see "What is not covered").

**72 h after submission the job is ended by its time limit**, whether the run failed or
finished normally. From then on no task of it can be resubmitted in the Azure portal: a failed
sample needs a new run. Until then a failed task can be resubmitted in the portal, and the pool
starts a node for it. The task records stay readable after the job has ended.

What can still be looked at, and what removes it:

| Evidence | Where | Gone when |
|---|---|---|
| Each sample's pipeline log, `<run>/<sample>_out.txt` | Output container | Never, unless deleted |
| Result archives | Output container | Never, unless deleted |
| Task records: state, start and end time, exit code, failure reason | The Batch job | The job is deleted. The 72 h limit does not remove them |
| Why the job ended (terminate reason) | The Batch job | The job is deleted |
| The pool's formula and its latest autoscale evaluation | The pool | The pool is deleted. Only the latest evaluation is kept, never the history |
| Files on a node: output of the start task, the live log of a running task, system logs | The node | The node is removed, about ten minutes after its sample has finished |

So:

- Delete the pool and job of a failed run only after it has been looked at: the task records go
  with the job. The run page of the web app reads them from the job as well.
- Anything that needs the node itself has to be collected while the node exists, which is
  during the run. Afterwards only the sample log in the output container is left of what
  happened on it. A task that only reports, added to the run's pool through a separate job, can
  collect it without touching the run (done on 2026-12-10, `Aletechdev/aledb-azure-ops` pull
  request 21).
- A sample that never started has no log in the output container. Its task record is the only
  trace.

## What is not covered

- **Pools created before the formula fix.** A pool keeps the formula it was created with. Pools
  created before the fix was deployed still start their nodes when task counts go missing, so
  delete them, and their jobs, when the run is done: `pipeline/scripts/stop_batch_run.py <run>`
  or `pipeline/scripts/cleanup_batch_pools.py` and `pipeline/scripts/cleanup_batch_jobs.py`.
- Empty pools and finished jobs are not deleted. With the fixed formula they cost nothing, but
  they count against the account quota; the same scripts remove them. Deleting them
  automatically is planned as a later change. It has to come with a change to the Pipeline
  pages: the run page reads its task list from the Batch job, so a run whose job is deleted
  shows nothing, and a failed sample can no longer be resubmitted in the portal.
- The web server's clock is written into the formula as the pool's creation time. If that clock
  were more than 5 minutes behind, a new pool would skip its start-up period and wait one
  evaluation (5 minutes) longer for its nodes.
- A pool where only some nodes fail to start keeps the failed nodes until the remaining
  tasks finish on the healthy ones.
- Pools created by the `batch-amp` command-line tool have none of these guards.

## Checking a pool

`pipeline/scripts/stop_batch_run.py <run>`, run inside the `aledb-web` container, shows a run's
pool and task state and can stop it by deleting both. The
pool's last autoscale evaluation, including the `stalled` value, is on the pool's Scale page
in the Azure portal.
