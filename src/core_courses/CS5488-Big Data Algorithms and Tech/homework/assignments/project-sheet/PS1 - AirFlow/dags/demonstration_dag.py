from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.sensors.python import PythonSensor
from airflow.providers.apache.hdfs.hooks.webhdfs import WebHDFSHook  #
from datetime import datetime, timedelta
import json
import random
import time
import os

LOCAL_FILE_PATH = "/opt/airflow/data_source/access_log.json"
HDFS_TARGET_DIR = "/raw/clicks"


def generate_mock_data():
    print("Generating mock clickstream data...")
    events = []
    for _ in range(500):
        events.append(
            {
                "user_id": random.randint(1000, 9999),
                "timestamp": time.time(),
                "action": "click",
                "page_id": f"/product/{random.randint(1, 100)}",
            }
        )

    os.makedirs(os.path.dirname(LOCAL_FILE_PATH), exist_ok=True)
    with open(LOCAL_FILE_PATH, "w") as f:
        json.dump(events, f)

    os.chmod(LOCAL_FILE_PATH, 0o666)
    print(f"Data generated at {LOCAL_FILE_PATH}")


def check_file_exists():
    return os.path.exists(LOCAL_FILE_PATH)


def upload_to_hdfs_standard(**kwargs):
    print("Initializing WebHDFS Hook...")
    hook = WebHDFSHook(webhdfs_conn_id="webhdfs_default")

    timestamp = kwargs["ts_nodash"]
    dynamic_hdfs_path = f"{HDFS_TARGET_DIR}/access_log_{timestamp}.json"
    print(f"Uploading {LOCAL_FILE_PATH} to {dynamic_hdfs_path}...")

    hook.load_file(
        source=LOCAL_FILE_PATH, destination=dynamic_hdfs_path, overwrite=True
    )
    print("Upload successful!")


def cleanup_local():
    if os.path.exists(LOCAL_FILE_PATH):
        os.remove(LOCAL_FILE_PATH)
        print("Local file cleaned up.")


default_args = {
    "owner": "cs",
    "retries": 1,
    "retry_delay": timedelta(seconds=10),
}

with DAG(
    dag_id="web_log_ingestion_pipeline",
    default_args=default_args,
    start_date=datetime(2025, 1, 1),
    schedule_interval="@daily",
    catchup=False,
    tags=["big-data", "ingestion", "standard-api"],
) as dag:

    task_generate = PythonOperator(
        task_id="generate_mock_logs", python_callable=generate_mock_data
    )

    task_wait_for_file = PythonSensor(
        task_id="wait_for_log_file",
        python_callable=check_file_exists,
        poke_interval=5,
        timeout=60,
    )

    task_upload = PythonOperator(
        task_id="upload_to_hdfs", python_callable=upload_to_hdfs_standard
    )

    task_cleanup = PythonOperator(
        task_id="cleanup_local", python_callable=cleanup_local
    )

    task_generate >> task_wait_for_file >> task_upload >> task_cleanup
