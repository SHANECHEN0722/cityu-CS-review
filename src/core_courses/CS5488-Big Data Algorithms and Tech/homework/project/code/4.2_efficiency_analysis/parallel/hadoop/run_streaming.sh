#!/usr/bin/env bash
set -euo pipefail

: "${HDFS_INPUT:?Set HDFS_INPUT to the Hadoop input path}"
: "${HDFS_OUTPUT:?Set HDFS_OUTPUT to a non-existing Hadoop output path}"
: "${SNAPSHOT_DATE:?Set SNAPSHOT_DATE as YYYY-MM-DD}"

NUM_REDUCERS="${NUM_REDUCERS:-4}"
STREAMING_JAR="${HADOOP_STREAMING_JAR:-}"

if [[ -z "${STREAMING_JAR}" ]]; then
  if [[ -z "${HADOOP_HOME:-}" ]]; then
    echo "Set HADOOP_HOME or HADOOP_STREAMING_JAR." >&2
    exit 1
  fi

  STREAMING_JAR="$(find "${HADOOP_HOME}/share/hadoop/tools/lib" \
    -name 'hadoop-streaming-*.jar' | head -n 1)"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMON_DIR="${SCRIPT_DIR}/../common"

hadoop jar "${STREAMING_JAR}" \
  -D mapreduce.job.name="NYC311-Efficiency-${SNAPSHOT_DATE}" \
  -D mapreduce.job.reduces="${NUM_REDUCERS}" \
  -files "${SCRIPT_DIR}/mapper.py,${SCRIPT_DIR}/reducer.py,${COMMON_DIR}/parallel_contract.py" \
  -cmdenv NYC311_SNAPSHOT_DATE="${SNAPSHOT_DATE}" \
  -cmdenv PYTHONIOENCODING="utf-8" \
  -mapper "python3 mapper.py" \
  -combiner "python3 reducer.py" \
  -reducer "python3 reducer.py" \
  -input "${HDFS_INPUT}" \
  -output "${HDFS_OUTPUT}"
