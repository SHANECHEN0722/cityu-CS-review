#!/usr/bin/env bash
set -euo pipefail

: "${INPUT_DIR:?Set INPUT_DIR to a local or HDFS Spark Parquet path}"
: "${OUTPUT_DIR:?Set OUTPUT_DIR to the driver-side result directory}"
: "${SNAPSHOT_DATE:?Set SNAPSHOT_DATE as YYYY-MM-DD}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SPARK_MASTER_VALUE="${SPARK_MASTER:-local[*]}"
SHUFFLE_PARTITIONS_VALUE="${SHUFFLE_PARTITIONS:-16}"
DRIVER_MEMORY_VALUE="${DRIVER_MEMORY:-2g}"
EXECUTOR_MEMORY_VALUE="${EXECUTOR_MEMORY:-2g}"

ARGS=(
  --master "${SPARK_MASTER_VALUE}"
  --conf "spark.driver.memory=${DRIVER_MEMORY_VALUE}"
  --conf "spark.executor.memory=${EXECUTOR_MEMORY_VALUE}"
  --conf "spark.sql.adaptive.enabled=true"
  --conf "spark.ui.enabled=false"
  "${SCRIPT_DIR}/spark_efficiency.py"
  --input-dir "${INPUT_DIR}"
  --output-dir "${OUTPUT_DIR}"
  --snapshot-date "${SNAPSHOT_DATE}"
  --shuffle-partitions "${SHUFFLE_PARTITIONS_VALUE}"
)

if [[ "${NO_CACHE:-0}" == "1" ]]; then
  ARGS+=(--no-cache)
fi

spark-submit "${ARGS[@]}"
