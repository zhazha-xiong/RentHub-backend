"""0004：`users.nickname` 列宽 32 → 16。

对应 02 第 2.2.1 节修订：昵称改为 varchar(16)，接口校验 2–16 字。
降级时按 varchar(32) 回退；若已有超长数据，降级不会截断（只是放宽列宽）。
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_nickname_width"
down_revision: str | Sequence[str] | None = "0003_orders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 先截断到 16 字，避免加约束时因存量超长值失败
    op.execute(
        "update users set nickname = left(nickname, 16) "
        "where char_length(nickname) > 16"
    )
    op.execute("alter table users alter column nickname type varchar(16)")


def downgrade() -> None:
    op.execute("alter table users alter column nickname type varchar(32)")
