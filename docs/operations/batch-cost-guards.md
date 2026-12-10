# Azure Batch cost guards for web-submitted runs

A run submitted from the Pipeline page creates one Batch pool, one job and one task per
sample. The pool is billed per node for as long as nodes exist, whether or not they do
useful work. These guards make sure a pool cannot stay up indefinitely. All three are
enforced by Azure Batch itself, so they hold even if the web server is down.

| Guard | What it stops | Default | Environment override |
|---|---|---|---|
| Task time limit | A sample that hangs and keeps its node | 48 h | `AZURE_BATCH_TASK_MAX_HOURS` |
| Stall rule in the autoscale formula | Nodes that fail their start task, so tasks wait and none ever runs | 60 min | `AZURE_BATCH_POOL_STALL_MINUTES` |
| Job time limit | Anything else: the whole run is ended, started or not | 72 h | `AZURE_BATCH_JOB_MAX_HOURS` |

Overrides go in the web container's env file and need a container restart. They apply to
runs submitted after the restart; existing pools and jobs keep the settings they were
created with.

## How each guard behaves

**Normal run.** The pool follows the number of waiting or running tasks, up to one node per
sample, and scales to 0 within about ten minutes of the last task finishing. Nothing changes
here.

**Task time limit.** Batch stops the task and marks it failed. Its `stdout` is still uploaded
to the output container. The run page shows the failure reason. Other samples are unaffected.

**Stall rule.** If tasks have been waiting for the whole stall window and not one has been
running during it, the pool scales to 0. The tasks stay queued and the pool stays at 0, so
the run does not recover by itself: fix the cause (usually the node image or `amp.tar`) and
resubmit under a new run name. Nodes take 5 to 15 minutes to become ready in a normal run, so
60 minutes without a single running task means the nodes are not usable.

**Job time limit.** Batch terminates the job and every task still waiting or running. With no
tasks left the pool scales to 0. Set this above the task limit, or it cuts long samples short.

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
| The run ended about 72 h after submission; samples that were waiting or running are failed | Job time limit | The job is `completed` with terminate reason `MaxWallClockTimeExpiry` | Find out why it took that long first (quota, a few very long samples). Raise `AZURE_BATCH_JOB_MAX_HOURS` only if the run is really that long |
| A sample failed within minutes | Not a guard: the pipeline itself | The sample log: empty or a few lines means it failed before or at the start of `amp.sh` (input files, `amp.tar`, the container) | Fix and resubmit |
| Samples wait 5 to 20 minutes before they start | Normal: node start | — | Nothing |
| A run that finished days ago has nodes, or shows up in the bill | Not a guard: the formula starts nodes on a finished pool (issue 91, case 3) | Pool → Scale: resize times after the run ended | Delete the pool and job |

From the command line, with the run name as pool and job id:

```bash
az batch account login -g rg-ALEdb -n ale
az batch job show --job-id <run> --query '{state:state, reason:executionInfo.terminateReason}'
az batch task list --job-id <run> --query '[].{id:id, state:state, start:executionInfo.startTime, end:executionInfo.endTime, exit:executionInfo.exitCode, failure:executionInfo.failureInfo}'
az batch pool show --pool-id <run> --query '{nodes:currentDedicatedNodes, target:targetDedicatedNodes, lastEvaluation:autoScaleRun}'
```

## What is not covered

- **A finished pool starts nodes again.** When Batch has too few task-count samples, the formula
  asks for the starting number of nodes, also when no task is left. Pools of finished runs were
  billed about 3,150 DKK in November 2026 that way (issue 91, case 3). The guards above do not
  stop it. Until the formula is fixed, delete the pool and job of every run when it is done:
  `pipeline/scripts/stop_batch_run.py <run>` or `pipeline/scripts/cleanup_batch_pools.py` and
  `pipeline/scripts/cleanup_batch_jobs.py`. They also count against the account quota.
- A pool where only some nodes fail to start keeps the failed nodes until the remaining
  tasks finish on the healthy ones.
- Pools created by the `batch-amp` command-line tool have none of these guards.

## Checking a pool

`pipeline/scripts/stop_batch_run.py <run>`, run inside the `aledb-web` container, shows a run's
pool and task state and can stop it by deleting both. The
pool's last autoscale evaluation, including the `stalled` value, is on the pool's Scale page
in the Azure portal.
