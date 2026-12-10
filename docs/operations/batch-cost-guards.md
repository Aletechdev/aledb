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

## What is not covered

- Empty pools and finished jobs are not deleted. They cost nothing but count against the
  account quota. Remove them with `pipeline/scripts/cleanup_batch_pools.py` and
  `pipeline/scripts/cleanup_batch_jobs.py`.
- A pool where only some nodes fail to start keeps the failed nodes until the remaining
  tasks finish on the healthy ones.
- Pools created by the `batch-amp` command-line tool have none of these guards.

## Checking a pool

`pipeline/scripts/stop_batch_run.py` shows a run's pool and task state and can stop it. The
pool's last autoscale evaluation, including the `stalled` value, is on the pool's Scale page
in the Azure portal.
