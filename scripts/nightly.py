"""本地手动触发夜间任务。

用法：
    python scripts/nightly.py            # 价格统计 + 超期清理
    python scripts/nightly.py --stats    # 只跑价格统计
    python scripts/nightly.py --cleanup  # 只跑超期清理

连跑两次应看到「price_stats 行数不变」，说明任务幂等。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.db import SessionLocal
from app.services import jobs


def main() -> int:
    parser = argparse.ArgumentParser(description="手动触发夜间任务")
    parser.add_argument("--stats", action="store_true", help="只跑价格统计")
    parser.add_argument("--cleanup", action="store_true", help="只跑超期清理")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.stats:
            result = jobs.run_price_stats_only(db)
        elif args.cleanup:
            result = jobs.run_cleanup_only(db)
        else:
            result = jobs.run_nightly(db)
    finally:
        db.close()

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in ("ok", "skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
