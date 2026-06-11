"""一次性回填：给存量飞书映射补 platform / platform_user_id。

背景：映射表新增 platform_user_id-index GSI 以支持多平台归属。存量飞书记录只有
feishu_open_id，无 platform_user_id，不会出现在新 GSI 中。本脚本把每条存量记录的
platform 置为 "feishu"、platform_user_id 置为 feishu_open_id。

幂等：仅当 platform_user_id 不存在时才写（ConditionExpression），可重复运行。

用法（凭证走 IAM Role / aws sso / 本地 default profile）：
    python infra/backfill_platform.py            # 干跑，仅打印将要回填的条数
    python infra/backfill_platform.py --apply     # 实际写入

上线顺序：先 create_table.py 加好 GSI（在线扩容）→ 跑本脚本 → 部署新代码。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import boto3  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402

from app.config import settings  # noqa: E402


def _scan_all(table):
    items, kwargs = [], {}
    while True:
        resp = table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items


def backfill(apply: bool) -> None:
    table = boto3.resource("dynamodb", region_name=settings.aws_region).Table(
        settings.mapping_table_name)
    items = _scan_all(table)

    todo = [it for it in items
            if not it.get("platform_user_id") and it.get("feishu_open_id")]
    print(f"扫描 {len(items)} 条，待回填 {len(todo)} 条"
          f"（已有 platform_user_id 的跳过）。")
    if not apply:
        print("干跑模式，未写入。加 --apply 实际执行。")
        return

    done = 0
    for it in todo:
        try:
            table.update_item(
                Key={"kiro_user_id": it["kiro_user_id"]},
                UpdateExpression="SET platform = :p, platform_user_id = :pid",
                ConditionExpression="attribute_not_exists(platform_user_id)",
                ExpressionAttributeValues={
                    ":p": "feishu", ":pid": it["feishu_open_id"]},
            )
            done += 1
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                continue  # 已被回填，幂等跳过
            raise
    print(f"回填完成：写入 {done} 条。")


if __name__ == "__main__":
    backfill(apply="--apply" in sys.argv)
