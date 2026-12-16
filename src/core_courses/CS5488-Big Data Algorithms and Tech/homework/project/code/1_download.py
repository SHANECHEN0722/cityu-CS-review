
import requests
import json
import gzip
import time

from pathlib import Path
from datetime import date
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ============================================================
# 1. 基本配置
# ============================================================

API_URL = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"

# 下载模式：
# "2025"：2025年至今
# "2020"：2020年至今
DOWNLOAD_MODE = "2025"

# API 每次请求的记录数
PAGE_SIZE = 10000

# 数据保存目录
OUTPUT_DIR = Path("NYC311_Data")


# ============================================================
# 2. 创建 Session，配置自动重试
# ============================================================

def create_session():

    session = requests.Session()

    retry_strategy = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"]
    )

    adapter = HTTPAdapter(max_retries=retry_strategy)

    session.mount("https://", adapter)
    session.mount("http://", adapter)

    session.headers.update({
        "User-Agent": "NYC311-Student-Research/1.0",
        "Accept": "application/json"
    })

    return session


SESSION = create_session()


# ============================================================
# 3. 确定数据下载时间范围
# ============================================================

def get_date_range(mode):

    today = date.today()

    if mode == "2025":
        start_date = date(2025, 1, 1)

    elif mode == "2020":
        start_date = date(2020, 1, 1)

    else:
        raise ValueError(
            "DOWNLOAD_MODE 只能设置为 '2025' 或 '2020'"
        )

    # 结束时间采用左闭右开区间
    # 包含今天整天的数据
    end_exclusive = date.fromordinal(
        today.toordinal() + 1
    )

    return start_date, end_exclusive


# ============================================================
# 4. 查询符合时间条件的记录总数
# ============================================================

def get_total_count(start_date, end_exclusive):

    where_condition = (
        f"created_date >= '{start_date.isoformat()}T00:00:00' "
        f"AND created_date < '{end_exclusive.isoformat()}T00:00:00'"
    )

    params = {
        "$select": "count(*) as total",
        "$where": where_condition
    }

    response = SESSION.get(
        API_URL,
        params=params,
        timeout=60
    )

    response.raise_for_status()

    result = response.json()

    return int(result[0]["total"])


# ============================================================
# 5. 按月份生成下载时间区间
# ============================================================

def generate_months(start_date, end_exclusive):

    current_year = start_date.year
    current_month = start_date.month

    while True:

        month_start = date(
            current_year,
            current_month,
            1
        )

        if month_start >= end_exclusive:
            break

        if current_month == 12:

            next_month = date(
                current_year + 1,
                1,
                1
            )

        else:

            next_month = date(
                current_year,
                current_month + 1,
                1
            )

        query_start = max(
            month_start,
            start_date
        )

        query_end = min(
            next_month,
            end_exclusive
        )

        yield query_start, query_end

        current_year = next_month.year
        current_month = next_month.month


# ============================================================
# 6. 下载单个月的完整原始数据
# ============================================================

def download_one_month(month_start, month_end, output_dir):

    month_name = month_start.strftime("%Y-%m")

    output_file = (
        output_dir / f"nyc311_{month_name}.jsonl.gz"
    )

    temp_file = (
        output_dir / f"nyc311_{month_name}.part.gz"
    )

    # 已完成的月份自动跳过
    if output_file.exists() and output_file.stat().st_size > 0:

        print(f"[跳过] {month_name} 已经下载完成")

        return 0

    base_condition = (
        f"created_date >= '{month_start.isoformat()}T00:00:00' "
        f"AND created_date < '{month_end.isoformat()}T00:00:00'"
    )

    last_key = None
    total_downloaded = 0

    print(f"\n开始下载：{month_name}")

    try:

        with gzip.open(
            temp_file,
            "wt",
            encoding="utf-8"
        ) as file:

            while True:

                where_condition = base_condition

                # 使用 unique_key 进行分页
                if last_key is not None:

                    where_condition += (
                        f" AND unique_key > '{last_key}'"
                    )

                params = {
                    "$where": where_condition,
                    "$order": "unique_key ASC",
                    "$limit": PAGE_SIZE
                }

                response = SESSION.get(
                    API_URL,
                    params=params,
                    timeout=180
                )

                response.raise_for_status()

                records = response.json()

                if not records:
                    break

                # 不修改记录，完整保存 API 返回的字段
                for record in records:

                    file.write(
                        json.dumps(
                            record,
                            ensure_ascii=False
                        ) + "\n"
                    )

                last_key = records[-1]["unique_key"]

                downloaded = len(records)

                total_downloaded += downloaded

                print(
                    f"  已下载：{total_downloaded:,} 条",
                    end="\r"
                )

                if downloaded < PAGE_SIZE:
                    break

                time.sleep(0.2)

        # 完成后再改为正式文件名
        temp_file.replace(output_file)

        print(
            f"\n[完成] {month_name}："
            f"{total_downloaded:,} 条"
        )

        return total_downloaded

    except Exception:

        print(f"\n[失败] {month_name}")
        print("下载未完成，请检查网络或 API 状态。")

        raise


# ============================================================
# 7. 主程序
# ============================================================

def main():

    start_date, end_exclusive = get_date_range(
        DOWNLOAD_MODE
    )

    output_dir = OUTPUT_DIR / DOWNLOAD_MODE

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    print("=" * 60)
    print("NYC 311 原始数据下载程序")
    print("=" * 60)

    print(f"下载模式：{DOWNLOAD_MODE}")
    print(f"开始日期：{start_date}")
    print(f"结束日期：{end_exclusive}（不包含）")
    print(f"保存目录：{output_dir.resolve()}")

    print("\n正在查询数据总量...")

    total_count = get_total_count(
        start_date,
        end_exclusive
    )

    print(
        f"符合条件的记录总数：{total_count:,}"
    )

    print("\n开始按月份下载完整原始数据...")

    downloaded_total = 0

    for month_start, month_end in generate_months(
        start_date,
        end_exclusive
    ):

        count = download_one_month(
            month_start,
            month_end,
            output_dir
        )

        downloaded_total += count

    print("\n" + "=" * 60)
    print("数据下载任务结束")
    print("=" * 60)

    print(f"API 查询总记录数：{total_count:,}")
    print(f"本次实际下载记录数：{downloaded_total:,}")
    print(f"保存目录：{output_dir.resolve()}")


# ============================================================
# 8. 程序入口
# ============================================================

if __name__ == "__main__":
    main()
