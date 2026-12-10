import datetime
from unittest import mock

from django.test import SimpleTestCase

from pipeline import config
from pipeline.azure_pipeline_util import autoscale_formula, create_job


class AutoscaleFormulaTests(SimpleTestCase):

    def test_pool_size_follows_pending_tasks_up_to_one_node_per_sample(self):
        formula = autoscale_formula(28, stall_minutes=60)
        self.assertIn('startingNumberOfVMs = 28;maxNumberofVMs = 28;', formula)
        self.assertIn('min(maxNumberofVMs, pendingTaskSamples)', formula)

    def test_stalled_run_scales_to_zero(self):
        formula = autoscale_formula(5, stall_minutes=45)
        self.assertIn('stallWindow = 45 * TimeInterval_Minute;', formula)
        self.assertIn('max($RunningTasks.GetSample(stallWindow, 90)) == 0', formula)
        self.assertIn('min($PendingTasks.GetSample(stallWindow, 90)) > 0', formula)
        self.assertIn('$TargetDedicatedNodes = stalled ? 0 :', formula)

    def test_stall_window_defaults_to_config(self):
        self.assertIn('stallWindow = {} * TimeInterval_Minute;'.format(config.POOL_STALL_MINUTES),
                      autoscale_formula(1))


class JobConstraintTests(SimpleTestCase):

    def test_job_has_a_wall_clock_limit(self):
        client = mock.Mock()
        create_job(batch_client=client, job_id='run', pool_id='run')
        job = client.job.add.call_args[0][0]
        self.assertEqual(job.constraints.max_wall_clock_time,
                         datetime.timedelta(hours=config.JOB_MAX_WALL_CLOCK_HOURS))
        self.assertEqual(job.pool_info.pool_id, 'run')
