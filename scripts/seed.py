"""种子数据：3 份草稿，覆盖 pending_review / effective / rejected 三种状态。

全部为虚构数据，不含任何真实个人信息或企业信息。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import configure, create_all, get_session_factory  # noqa: E402
from app.models import Draft  # noqa: E402

ORG_A = "org-a"

#: 固定的 UUID 尾号，便于文档与 curl 示例直接引用
SEED_DRAFTS = [
    {
        "id": "00000000-0000-0000-0000-000000000007",
        "status": "pending_review",
        "channel": "wechat_article",
        "title": "春季资源对接会邀请",
        "content": (
            "各位会员：我们诚挚邀请您参加 2026 年春季资源对接会。"
            "活动时间：2026-03-18 14:30-17:00。"
            "地点：厦门国际会展中心 3 层 A 厅。"
            "主讲：林晓峰。"
            "费用：免费。"
            "报名请点击 {{signup_link}}。"
        ),
        "variants": {
            "short": "春季资源对接会",
            "medium": "诚邀参加 2026 年春季资源对接会，3 月 18 日下午",
        },
    },
    {
        "id": "00000000-0000-0000-0000-000000000008",
        "status": "effective",
        "channel": "community",
        "title": "会员日通知（已生效）",
        "content": (
            "本周会员日定于 2026-03-20 19:00 开始。"
            "地点：软件园二期 8 号楼一层。"
            "费用：￥0/人。"
            "报名入口 {{signup_link}}，名额有限。"
        ),
        "variants": {"short": "会员日通知", "medium": "会员日 3 月 20 日晚七点"},
    },
    {
        "id": "00000000-0000-0000-0000-000000000009",
        "status": "rejected",
        "channel": "xiaohongshu",
        "title": "招商沙龙（已退回）",
        "content": (
            "招商沙龙来了。时间：2026-04-02 09:30-12:00。"
            "地点：环岛路会展片区 B 座。"
            "费用：￥299/人。"
            "报名 {{signup_link}}。"
        ),
        "variants": {"short": "招商沙龙", "medium": "招商沙龙 4 月 2 日上午"},
    },
]


def seed(database_url: str | None = None) -> int:
    if database_url:
        os.environ["DATABASE_URL"] = database_url
    configure(database_url)
    create_all()

    session = get_session_factory()()
    created = 0
    try:
        for spec in SEED_DRAFTS:
            if session.get(Draft, spec["id"]) is not None:
                continue
            session.add(
                Draft(
                    id=spec["id"],
                    org_id=ORG_A,
                    site_id="site-default",
                    channel=spec["channel"],
                    job_id=spec["id"].replace("00000000-0000-0000-0000-0000000000", "job-0000-0000-0000-00000000"),
                    status=spec["status"],
                    content=spec["content"],
                    content_json={"title": spec["title"], "variants": spec["variants"]},
                    meta={"seeded": True, "title": spec["title"]},
                    created_by="seed",
                )
            )
            created += 1
        session.commit()
        # 只数种子草稿本身；改写产生的子草稿不计入，避免把总数误当种子数
        seeded = sum(1 for spec in SEED_DRAFTS if session.get(Draft, spec["id"]) is not None)
        total = session.query(Draft).count()
    finally:
        session.close()

    # 第一行固定为 drafts=<种子数>，与 README 的期望输出一致；
    # 第二行给全表总数，便于区分种子稿与改写子稿。
    print(f"drafts={seeded}")
    print(f"total={total} (seeded={seeded}, rewritten={total - seeded}, created_now={created})")
    return seeded


def main() -> int:
    parser = argparse.ArgumentParser(description="写入种子草稿")
    parser.add_argument("--database-url", default=None, help="覆盖 DATABASE_URL")
    args = parser.parse_args()
    seed(args.database_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
