import datetime
from unittest import mock

from django.test import SimpleTestCase

from pipeline import config
from pipeline.azure_pipeline_util import AUTOSCALE_INTERVAL_MINUTES, autoscale_formula, create_job, create_pool


class AutoscaleFormulaTests(SimpleTestCase):

    CREATED = datetime.datetime(2026, 12, 10, 9, 30, 0)

    def test_pool_size_follows_pending_tasks_up_to_one_node_per_sample(self):
        formula = autoscale_formula(28, stall_minutes=60, created=self.CREATED)
        self.assertIn('startingNumberOfVMs = 28;maxNumberofVMs = 28;', formula)
        self.assertIn('min(maxNumberofVMs, pendingTaskSamples)', formula)

    def test_starting_node_count_is_used_only_while_the_pool_is_starting_up(self):
        # Issue 91, case 3: used at any age, it restarted the nodes of finished pools.
        formula = autoscale_formula(28, stall_minutes=60, created=self.CREATED)
        self.assertIn('lifetime = time() - time("2026-12-10T09:30:00Z");', formula)
        self.assertIn('startingUp = lifetime < {} * TimeInterval_Minute;'.format(AUTOSCALE_INTERVAL_MINUTES),
                      formula)
        self.assertEqual(formula.count('? startingNumberOfVMs'), 2)
        self.assertEqual(formula.count('startingUp ? startingNumberOfVMs'), 2)

    def test_missing_task_counts_fall_back_to_the_last_count(self):
        formula = autoscale_formula(28, stall_minutes=60, created=self.CREATED)
        self.assertIn('pendingTaskSamplePercent < 70 ? max(0, $PendingTasks.GetSample(1))', formula)
        self.assertNotIn('pendingTaskSamplePercent < 70 ? startingNumberOfVMs', formula)

    def test_stalled_run_scales_to_zero(self):
        formula = autoscale_formula(5, stall_minutes=45, created=self.CREATED)
        self.assertIn('stallWindow = 45 * TimeInterval_Minute;', formula)
        self.assertIn('max($RunningTasks.GetSample(stallWindow, 90)) == 0', formula)
        self.assertIn('min($PendingTasks.GetSample(stallWindow, 90)) > 0', formula)
        self.assertIn('(stalled ? 0 : min(maxNumberofVMs, pendingTaskSamples))', formula)

    def test_stalled_pool_stays_at_zero_while_stall_window_counts_are_missing(self):
        formula = autoscale_formula(5, stall_minutes=45, created=self.CREATED)
        self.assertIn(': (lifetime > stallWindow && $TargetDedicatedNodes == 0 && pendingTaskSamples > 0);',
                      formula)

    def test_stall_window_defaults_to_config(self):
        self.assertIn('stallWindow = {} * TimeInterval_Minute;'.format(config.POOL_STALL_MINUTES),
                      autoscale_formula(1))


class LimitFromEnvironmentTests(SimpleTestCase):

    def test_unset_or_empty_variable_gives_the_default(self):
        with mock.patch.dict('os.environ', {'X_LIMIT': ''}):
            self.assertEqual(config._positive_number('X_LIMIT', 48), 48)
        with mock.patch.dict('os.environ', clear=True):
            self.assertEqual(config._positive_number('X_LIMIT', 48), 48)

    def test_value_is_read_and_must_be_above_zero(self):
        with mock.patch.dict('os.environ', {'X_LIMIT': '36'}):
            self.assertEqual(config._positive_number('X_LIMIT', 48), 36.0)
        with mock.patch.dict('os.environ', {'X_LIMIT': '0'}):
            with self.assertRaises(ValueError):
                config._positive_number('X_LIMIT', 48)


class JobConstraintTests(SimpleTestCase):

    def test_job_has_a_wall_clock_limit(self):
        client = mock.Mock()
        create_job(batch_client=client, job_id='run', pool_id='run')
        job = client.job.add.call_args[0][0]
        self.assertEqual(job.constraints.max_wall_clock_time,
                         datetime.timedelta(hours=config.JOB_MAX_WALL_CLOCK_HOURS))
        self.assertEqual(job.pool_info.pool_id, 'run')


class PoolNetworkTests(SimpleTestCase):

    def test_pool_denies_ssh_from_the_internet(self):
        # Issue 101: without this, port 22 of every node answers on a public address.
        client = mock.Mock()
        create_pool(batch_client=client, pool_id='run', vm_size='STANDARD_E2ds_V5', vm_count=3)
        pool = client.pool.add.call_args[0][0]
        nat_pools = pool.network_configuration.endpoint_configuration.inbound_nat_pools
        self.assertEqual(len(nat_pools), 1)
        self.assertEqual(nat_pools[0].backend_port, 22)
        self.assertEqual(nat_pools[0].protocol, 'tcp')
        ports = nat_pools[0].frontend_port_range_end - nat_pools[0].frontend_port_range_start + 1
        self.assertGreaterEqual(ports, config.DEDICATED_POOL_NODE_COUNT_LIMIT)
        rules = nat_pools[0].network_security_group_rules
        self.assertEqual([(r.access, r.source_address_prefix) for r in rules], [('deny', 'Internet')])
