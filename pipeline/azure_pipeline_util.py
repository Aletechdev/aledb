import re
import io
import datetime
from io import StringIO
import os
import sys
import time
import csv

from azure.storage.blob import (
    BlobServiceClient,
    BlobSasPermissions,
    generate_container_sas,
    generate_blob_sas, BlobProperties
)
from azure.batch import BatchServiceClient
from azure.batch.batch_auth import SharedKeyCredentials
import azure.batch.models as batchmodels
from azure.core.exceptions import ResourceExistsError
from msrestazure.azure_active_directory import ServicePrincipalCredentials

import pipeline.config as config

DEFAULT_ENCODING = "utf-8"


def get_input_directory_contents(directory, blob_service_client):
    # Trailing slash so 'foo' only matches the folder foo/, not foo_bar/
    # (a bare prefix once pulled a neighboring folder's archived CSV into a run).
    return blob_service_client.get_container_client(container=config.INPUT_CONTAINER_NAME).list_blobs(
        name_starts_with=directory.rstrip('/') + '/')


def get_input_directories():
    blob_service_client = BlobServiceClient(
        account_url=f"https://{config.STORAGE_ACCOUNT_NAME}.{config.STORAGE_ACCOUNT_DOMAIN}/",
        credential=config.STORAGE_ACCOUNT_KEY
    )
    return blob_service_client.get_container_client(container=config.INPUT_CONTAINER_NAME).walk_blobs(delimiter='/')


# input blob csv file
def get_pipeline_input_filenames_from_blob(csv_blob: BlobProperties, blob_service_client):
    container = blob_service_client.get_container_client(container=csv_blob.container)
    reader = csv.reader(StringIO(container.download_blob(blob=csv_blob).readall().decode()))
    run_details = {rows[0]: rows[1] for rows in reader}
    if run_details['additional read files'] == "" or run_details['additional read files'] == 'N/A' or run_details['additional read files'] == 'n/a':
        read_file_list = []
    else:
        read_file_list = run_details['additional read files'].split(",")
    read_file_list.append(run_details['filename'])
    read_file_list.append(run_details['filename2'])
    reference_file_list = run_details['reference file name(s)'].split(",")

    return {'read_files': read_file_list, 'reference_files': reference_file_list}


# input directory spit out dictionary of pipeline inputs from the data folder
def get_pipeline_inputs_from_directory(directory):
    blob_service_client = BlobServiceClient(
        account_url=f"https://{config.STORAGE_ACCOUNT_NAME}.{config.STORAGE_ACCOUNT_DOMAIN}/",
        credential=config.STORAGE_ACCOUNT_KEY
    )
    input_dict = {}

    for blob in get_input_directory_contents(directory, blob_service_client):
        blob_name = str(blob.name)
        if blob_name.endswith('.csv'):
            input_dict[blob_name] = [batchmodels.ResourceFile(auto_storage_container_name=config.INPUT_CONTAINER_NAME,
                                                              blob_prefix=blob_name)]
            name_dict = get_pipeline_input_filenames_from_blob(blob, blob_service_client)
            for file in name_dict['read_files']:
                input_dict[blob_name].append(
                    batchmodels.ResourceFile(auto_storage_container_name=config.INPUT_CONTAINER_NAME,
                                             blob_prefix=directory + '/' + file))
            for file in name_dict['reference_files']:
                input_dict[blob_name].append(
                    batchmodels.ResourceFile(auto_storage_container_name=config.INPUT_CONTAINER_NAME,
                                             blob_prefix=directory + '/' + file))

    return input_dict


# How often Batch re-evaluates a pool's autoscale formula. The formula also
# uses it as the length of the start-up period, so the two must stay equal.
AUTOSCALE_INTERVAL_MINUTES = 5


def autoscale_formula(vm_count, stall_minutes=None, created=None):
    """Autoscale formula for a run's pool.

    created is the pool's creation time (UTC); it defaults to now, which is
    right when the formula is built just before the pool is added.

    Start-up: until the pool is one evaluation interval old it asks for one
    node per sample, because Batch has no task counts for it yet.

    After that the pool follows the number of pending tasks (waiting or
    running), up to one node per sample, and drops to 0 when none are left.
    When Batch has too few recent task counts, the last count it does have is
    used. The earlier formula asked for the starting number of nodes in that
    case, at any age, so a pool whose run was long finished started all its
    nodes again whenever counts went missing (issue 91, case 3).

    The pool also drops to 0 when the run is stalled: tasks have been waiting
    for the whole stall window and not one has run. That is what a pool looks
    like when its nodes fail their start task (they never accept work but are
    still billed). Without this the pending tasks would hold the pool at full
    size for ever. A stalled pool stays at 0, also while counts for the stall
    window are missing; the run has to be resubmitted.

    Batch evaluates the right-hand side of && and ?: only when it is needed
    (checked against a pool on 2026-12-10), so GetSample(window, percent),
    which fails the whole evaluation when samples are short, is safe behind
    the GetSamplePercent checks.
    """
    if stall_minutes is None:
        stall_minutes = config.POOL_STALL_MINUTES
    if created is None:
        created = datetime.datetime.utcnow()
    return (
        'startingNumberOfVMs = {n};maxNumberofVMs = {n};'
        ' lifetime = time() - time("{created}");'
        ' startingUp = lifetime < {i} * TimeInterval_Minute;'
        ' pendingTaskSamplePercent = $PendingTasks.GetSamplePercent(180 * TimeInterval_Second);'
        'pendingTaskSamples = startingUp ? startingNumberOfVMs'
        ' : (pendingTaskSamplePercent < 70 ? max(0, $PendingTasks.GetSample(1))'
        ' : avg($PendingTasks.GetSample(180 * TimeInterval_Second)));'
        ' stallWindow = {m} * TimeInterval_Minute;'
        'stallKnown = $RunningTasks.GetSamplePercent(stallWindow) >= 90'
        ' && $PendingTasks.GetSamplePercent(stallWindow) >= 90;'
        ' stalled = stallKnown'
        ' ? (max($RunningTasks.GetSample(stallWindow, 90)) == 0'
        ' && min($PendingTasks.GetSample(stallWindow, 90)) > 0)'
        ' : (lifetime > stallWindow && $TargetDedicatedNodes == 0 && pendingTaskSamples > 0);'
        ' $TargetDedicatedNodes = startingUp ? startingNumberOfVMs'
        ' : (stalled ? 0 : min(maxNumberofVMs, pendingTaskSamples));'
        ' $NodeDeallocationOption = taskcompletion;'
    ).format(n=vm_count, m=stall_minutes, i=AUTOSCALE_INTERVAL_MINUTES,
             created=created.strftime('%Y-%m-%dT%H:%M:%SZ'))


def pool_network_configuration():
    """Close the SSH port of the nodes to the internet (issue 101).

    With the API version azure-batch 14 uses, Batch maps port 22 of every node to a
    public address unless the pool says otherwise. Nothing connects to the nodes over
    SSH: this app talks to the Batch service only. The rule is unnecessary from API
    version 2024-07-01 (azure-batch 15), which has no such mapping by default.

    The front-end range is 2000 ports, twice the node limit of a pool: the
    documentation does not say what happens when a pool has more nodes than ports.
    The numbers themselves do not matter, since the ports are denied.
    """
    return batchmodels.NetworkConfiguration(
        endpoint_configuration=batchmodels.PoolEndpointConfiguration(
            inbound_nat_pools=[batchmodels.InboundNATPool(
                name="SSH",
                protocol="tcp",
                backend_port=22,
                frontend_port_range_start=4000,
                frontend_port_range_end=5999,
                network_security_group_rules=[batchmodels.NetworkSecurityGroupRule(
                    priority=170,
                    access="deny",
                    source_address_prefix="Internet",
                )],
            )],
        ),
    )


def create_pool(
        batch_client: BatchServiceClient,
        pool_id: str,
        vm_size: str,
        vm_count: int):
    pool = batchmodels.PoolAddParameter(
        id=pool_id,
        virtual_machine_configuration=batchmodels.VirtualMachineConfiguration(
            image_reference=batchmodels.ImageReference(virtual_machine_image_id=config.VIRTUAL_MACHINE_ID),
            node_agent_sku_id=config.NODE_AGENT_SKU_ID),
        vm_size=vm_size,
        enable_auto_scale=True,
        auto_scale_formula=autoscale_formula(vm_count),
        auto_scale_evaluation_interval=datetime.timedelta(minutes=AUTOSCALE_INTERVAL_MINUTES),
        network_configuration=pool_network_configuration(),
        start_task=batchmodels.StartTask(
            # This startup script relocates Docker's storage directory from the default
            # /var/lib/docker (which uses the limited OS disk) to /mnt/docker (on the larger
            # ephemeral disk). This helps prevent overlay2 buildup from filling up /dev/root.
            # It then restarts Docker and loads the amp.tar image using /root/startup.sh.
            command_line=(
                "/bin/bash -c '\n"
                "sudo systemctl stop docker &&\n"
                "sudo mkdir -p /mnt/docker &&\n"
                "sudo rsync -aP /var/lib/docker/ /mnt/docker &&\n"
                "sudo sed -i \"s|^ExecStart=.*|ExecStart=/usr/bin/dockerd --data-root=/mnt/docker|\" /lib/systemd/system/docker.service &&\n"
                "sudo systemctl daemon-reexec &&\n"
                "sudo systemctl daemon-reload &&\n"
                "sudo systemctl start docker && sleep 5 &&\n"
                "sudo docker info | grep \"Docker Root Dir\" &&\n"
                "time /root/startup.sh\n"
                "'"
            ),
            resource_files=[batchmodels.ResourceFile(auto_storage_container_name=config.AMP_IMAGE_CONTAINER_NAME,
                                                     blob_prefix='amp.tar')],
            wait_for_success=True,
            max_task_retry_count=3,
            user_identity=batchmodels.UserIdentity(
                auto_user=batchmodels.AutoUserSpecification(
                    scope=batchmodels.AutoUserScope.pool,
                    elevation_level=batchmodels.ElevationLevel.admin)),

        )
    )
    try:
        print("Attempting to create pool:", pool.id)
        batch_client.pool.add(pool)
        print("Created pool:", pool.id)
    except batchmodels.BatchErrorException as err:
        if err.error.code != "PoolExists":
            raise
        else:
            print(f"Pool {pool.id!r} already exists")


def create_job(
        batch_client: BatchServiceClient,
        job_id: str,
        pool_id: str):
    # Backstop for anything the other guards miss: Batch ends the job, and with
    # it every task that is still waiting or running, once the limit is reached.
    # With no tasks left the pool scales to 0.
    job = batchmodels.JobAddParameter(
        id=job_id,
        pool_info=batchmodels.PoolInformation(pool_id=pool_id),
        constraints=batchmodels.JobConstraints(
            max_wall_clock_time=datetime.timedelta(hours=config.JOB_MAX_WALL_CLOCK_HOURS)))

    batch_client.job.add(job)


def build_sas_url(
        blob_service_client: BlobServiceClient,
        container_name: str,
        sas_token: str
) -> str:
    """Builds a signed URL for a blob

    :param blob_service_client: The blob service client
    :param container_name: The name of the blob container
    :param blob_name: The name of the blob
    :param sas_token: An SAS token
    """
    base_url = str(blob_service_client.url)
    if not base_url.endswith("/"):
        base_url += "/"

    return f"{base_url}{container_name}?{sas_token}"


def sample_name_from_csv(csv_key):
    return re.sub('[^a-zA-Z0-9\n\\+\.]', '-',
                  csv_key.split("/")[-1].replace(".csv", "").replace("+", "-"))


def batch_task_id(sample_name):
    # Azure Batch rejects task ids longer than 64 characters, and the web app
    # does not show that rejection, so the sample silently never runs. Keep the
    # tail: the A-F-I-R part at the end is what tells samples apart.
    return sample_name[-64:].lstrip('-')


def run_pipeline(directory, run_name, vm_size):
    batch_account_key = config.BATCH_ACCOUNT_KEY
    batch_account_name = config.BATCH_ACCOUNT_NAME
    batch_service_url = config.BATCH_ACCOUNT_URL

    blob_service_client = BlobServiceClient(
        account_url=f"https://{config.STORAGE_ACCOUNT_NAME}.{config.STORAGE_ACCOUNT_DOMAIN}/",
        credential=config.STORAGE_ACCOUNT_KEY
    )

    credentials = ServicePrincipalCredentials(
        client_id=config.CLIENT_ID,
        secret=config.SECRET,
        tenant=config.TENANT_ID,
        resource=config.RESOURCE
    )

    batch_client = BatchServiceClient(
        credentials,
        batch_url=batch_service_url)
    samples = get_pipeline_inputs_from_directory(directory=directory).items()

    # Refuse before any pool or job exists if two samples would share a task id.
    task_ids = {}
    for csv_key, _ in samples:
        sample_name = sample_name_from_csv(csv_key)
        task_id = batch_task_id(sample_name)
        if task_id in task_ids:
            raise ValueError("samples {} and {} would get the same Batch task id {}; nothing was submitted".format(
                task_ids[task_id], sample_name, task_id))
        task_ids[task_id] = sample_name

    create_pool(batch_client=batch_client, pool_id=run_name, vm_count=len(samples), vm_size=str(vm_size))

    create_job(batch_client=batch_client, job_id=run_name,
               pool_id=run_name)

    print('Adding {} tasks to job [{}]...'.format(len(samples), run_name))

    tasks = list()

    output_container_sas_url = build_sas_url(
        blob_service_client,
        container_name=config.OUTPUT_CONTAINER_NAME,
        sas_token=generate_container_sas(account_name=blob_service_client.account_name,
                                         account_key=config.STORAGE_ACCOUNT_KEY,
                                         container_name=config.OUTPUT_CONTAINER_NAME,
                                         permission=BlobSasPermissions.from_string('rw'),
                                         expiry=datetime.datetime.utcnow() + datetime.timedelta(
                                             days=7)))

    for csv_key, input_files in samples:
        sample_name = sample_name_from_csv(csv_key)

        output_file_path = '{}/alemutpipe-outputs/{}.tar.gz'.format(directory, sample_name)
        command = "/bin/bash -c \"sudo docker run --rm --network none -v $AZ_BATCH_TASK_WORKING_DIR/{}:/var/data -t --name amp{} " \
                  "aletechdev/amp bash -i -c \\\"source /root/.bashrc && time /amp.sh\\\" && mv " \
                  "$AZ_BATCH_TASK_WORKING_DIR/{}/alemutpipe-outputs/*.tar.gz " \
                  "$AZ_BATCH_TASK_WORKING_DIR/{}/alemutpipe-outputs/{}.tar.gz\"".format(directory, sample_name,
                                                                                        directory,
                                                                                        directory, sample_name)
        # Output file names above and below keep the full sample name; only the
        # Batch task id is shortened. display_name carries the full name.
        task_id = batch_task_id(sample_name)
        tasks.append(batchmodels.TaskAddParameter(
            id=task_id,
            display_name=sample_name,
            user_identity=batchmodels.UserIdentity(
                auto_user=batchmodels.AutoUserSpecification(
                    scope=batchmodels.AutoUserScope.pool,
                    elevation_level=batchmodels.ElevationLevel.admin)),
            command_line=command,
            resource_files=input_files,
            # A sample that hangs would otherwise keep its node, and the bill, for ever.
            constraints=batchmodels.TaskConstraints(
                max_wall_clock_time=datetime.timedelta(hours=config.TASK_MAX_WALL_CLOCK_HOURS)),
            output_files=[batchmodels.OutputFile(
                file_pattern=output_file_path,
                destination=batchmodels.OutputFileDestination(
                    container=batchmodels.OutputFileBlobContainerDestination(
                        path='{}/{}.tar.gz'.format(run_name, sample_name),
                        container_url=output_container_sas_url)),
                upload_options=batchmodels.OutputFileUploadOptions(
                    upload_condition=batchmodels.OutputFileUploadCondition.task_completion)),
                batchmodels.OutputFile(
                    file_pattern="../stdout.txt",
                    destination=batchmodels.OutputFileDestination(
                        container=batchmodels.OutputFileBlobContainerDestination(
                            path="{}/{}_out.txt".format(run_name, sample_name),
                            container_url=output_container_sas_url)),
                    upload_options=batchmodels.OutputFileUploadOptions(
                        upload_condition=batchmodels.OutputFileUploadCondition.task_completion)),
            ]
        )
        )

    batch_client.task.add_collection(run_name, tasks)


if __name__ == '__main__':
    run_pipeline('project_D_new_reference', 'testing_aledbamp_8')
