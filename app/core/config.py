"""配置加载。

所有配置来自环境变量或本地 `.env`（`.env` 不进仓库）。必填项缺失时启动直接失败，
并在异常里指出缺了哪个变量名，避免部署时靠猜。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # --- 必填 ---
    DATABASE_URL: str = Field(description="postgresql+psycopg://user:pass@host:5432/db")
    REDIS_URL: str = Field(description="redis://host:6379/0")
    JWT_SECRET: str = Field(description="JWT 签名密钥，随机 32 字节")
    MEDIA_SIGN_SECRET: str = Field(description="私有材料签名密钥，与 JWT_SECRET 分开")

    # --- 可选：令牌 ---
    JWT_ACCESS_TTL: int = 1800
    JWT_REFRESH_TTL: int = 86400
    JWT_REFRESH_TTL_REMEMBER: int = 604800
    JWT_ISSUER: str = "renthub"

    # --- 可选：登录锁定 ---
    LOGIN_MAX_FAIL: int = 5
    LOGIN_LOCK_SECONDS: int = 900
    # 锁定口径已定版（02 / 01 / 03 三处一致）：第 LOGIN_MAX_FAIL 次错密当场 423、不签发令牌。
    # 保留该开关只为兼容历史配置，默认值即最终口径；next_attempt 已废弃，不建议使用。
    LOGIN_LOCK_AFTER: Literal["immediately", "next_attempt"] = "immediately"

    # --- 可选：金额 ---
    SERVICE_FEE_RATE: str = "0.05"

    # --- 可选：媒体 ---
    MEDIA_ROOT: str = "./var/media"
    MEDIA_PUBLIC_PREFIX: str = "/media"
    MEDIA_URL_TTL: int = 600
    MEDIA_MAX_IMAGE_BYTES: int = 5 * 1024 * 1024
    MEDIA_MAX_IMAGE_COUNT: int = 12

    # --- 可选：检索 ---
    # 五分量权重，和必须为 1（默认 0.50 + 0.26 + 0.12 + 0.07 + 0.05）
    COMPOSITE_WEIGHT_FRESH: float = 0.50
    COMPOSITE_WEIGHT_PRICE: float = 0.26
    COMPOSITE_WEIGHT_TRUST: float = 0.12
    COMPOSITE_WEIGHT_TEXT: float = 0.07
    COMPOSITE_WEIGHT_POPULARITY: float = 0.05
    #: 收藏热度分量封顶值：favorite_count 超过它按它算，避免单条爆款压平整页
    COMPOSITE_POPULARITY_CAP: int = 50

    # --- 可选：AI ---
    LLM_BASE_URL: str | None = None
    LLM_API_KEY: str | None = None
    LLM_MODEL: str | None = None
    LLM_TIMEOUT_SECONDS: int = 30

    # --- 可选：跨域 ---
    # 逗号分隔的来源白名单，如 http://localhost:5173,http://127.0.0.1:5173
    # 留空表示不放行任何跨域来源（生产走同域反代时不需要）
    CORS_ORIGINS: str = ""

    # --- 可选：运行 ---
    ENV: Literal["local", "test", "prod"] = "local"
    LOG_LEVEL: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]

    @property
    def service_fee_rate(self) -> float:
        return float(self.SERVICE_FEE_RATE)

    @property
    def ai_enabled(self) -> bool:
        return bool(self.LLM_BASE_URL and self.LLM_API_KEY and self.LLM_MODEL)

    @model_validator(mode="after")
    def _composite_weights_sum_to_one(self) -> Settings:
        """综合排序五分量权重之和必须为 1，否则得分不可比、排序口径会漂移。"""
        total = (
            self.COMPOSITE_WEIGHT_FRESH
            + self.COMPOSITE_WEIGHT_PRICE
            + self.COMPOSITE_WEIGHT_TRUST
            + self.COMPOSITE_WEIGHT_TEXT
            + self.COMPOSITE_WEIGHT_POPULARITY
        )
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                "COMPOSITE_WEIGHT_* 五项之和必须为 1，当前为 "
                f"{total:.6f}（FRESH/PRICE/TRUST/TEXT/POPULARITY）"
            )
        return self

    @field_validator("JWT_SECRET", "MEDIA_SIGN_SECRET")
    @classmethod
    def _secret_long_enough(cls, value: str) -> str:
        if len(value) < 16:
            raise ValueError("密钥长度至少 16 字符")
        return value

    @model_validator(mode="after")
    def _secrets_must_differ(self) -> Settings:
        # MEDIA_SIGN_SECRET 与 JWT_SECRET 必须分开，否则一处泄露两处失守。
        # 放在模型级校验里，字段声明顺序变化也不会让这条失效。
        if self.JWT_SECRET == self.MEDIA_SIGN_SECRET:
            raise ValueError("MEDIA_SIGN_SECRET 不能与 JWT_SECRET 相同")
        return self


def missing_required(exc: Exception) -> list[str]:
    """从 pydantic 的校验失败里提取缺失的变量名。"""
    names: list[str] = []
    for err in getattr(exc, "errors", lambda: [])():
        loc = err.get("loc") or ()
        if loc:
            names.append(str(loc[0]))
    return names


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except Exception as exc:
        names = missing_required(exc)
        if names:
            raise RuntimeError(
                "缺少必填环境变量：" + "、".join(names) + "。请参考 .env.example 补齐后再启动。"
            ) from exc
        raise


settings = get_settings()
