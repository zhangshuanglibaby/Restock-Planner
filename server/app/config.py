from functools import lru_cache  # 缓存同一进程读取到的服务配置。
from pathlib import Path  # 固定 Markdown 资料的默认允许目录。
from pydantic import Field, field_validator  # 限定密钥长度并校验其内容。
from pydantic_settings import BaseSettings, SettingsConfigDict  # 从环境加载配置。


class Settings(BaseSettings):  # 集中管理服务启动时必需的环境变量。
    database_url: str  # 必须明确传入数据库连接地址。
    session_secret: str = Field(min_length=32)  # 不允许缺失或过短的签名密钥。
    trusted_origins: str = "http://localhost:8000,http://127.0.0.1:8000"  # 默认只信任本地同源服务。
    session_seconds: int = Field(default=28800, gt=0)  # 会话默认在八小时后失效。
    document_dir: Path = Path(__file__).resolve().parents[1] / "knowledge"  # 原文只写入服务端指定的资料目录。
    embedding_url: str | None = None  # 用户提供兼容 embeddings 请求的完整 API 地址后才连接外网。
    embedding_model: str | None = None  # 由用户明确指定火山引擎向量模型或推理接入点标识。
    embedding_api_key: str | None = Field(default=None, repr=False)  # 密钥仅从环境读取，配置展示时隐藏。
    embedding_dimensions: int = Field(default=1024, gt=0, le=2000)  # 固定向量列维度，变更时须迁移和全量重建。
    embedding_timeout_seconds: float = Field(default=10, gt=0, le=120)  # 外部请求必须有可控超时。
    chat_url: str | None = None  # 通用模型的完整流式聊天地址由用户提供。
    chat_model: str | None = None  # 通用模型标识独立于向量模型配置。
    chat_api_key: str | None = Field(default=None, repr=False)  # 通用模型密钥仅通过运行环境注入。
    chat_timeout_seconds: float = Field(default=30, gt=0, le=120)  # 流式连接设置明确的读取超时。
    evaluation_timeout_seconds: float = Field(default=120, gt=0, le=3600)  # 整组评测单独限制运行时间。
    model_config = SettingsConfigDict(env_prefix="APP_", env_file=Path(__file__).resolve().parents[1] / ".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True)  # 自动读取本地服务端配置，运行环境变量仍具有优先级且错误不显示密钥。

    @field_validator("session_secret")  # 排除空白及示例占位签名密钥。
    @classmethod  # 将校验方法声明为类方法。
    def reject_placeholder(cls, value: str) -> str:  # 检查实际运行时的密钥内容。
        if value.strip() != value or value.lower().startswith(("change-me", "replace-")) or len(set(value)) < 8:  # 禁用明显无效的密钥。
            raise ValueError("会话签名密钥必须是至少 32 位的随机值")  # 在启动阶段明确拒绝。
        return value  # 返回符合基本要求的原始密钥。

    @property  # 将可信来源配置转换为比较用的集合。
    def allowed_origins(self) -> set[str]:  # 只允许显式列出的完整来源。
        return {origin.strip().rstrip("/") for origin in self.trusted_origins.split(",") if origin.strip()}  # 清理分隔符及末尾斜线。


@lru_cache  # 单进程配置只读取一次。
def get_settings() -> Settings:  # 为应用启动及脚本提供统一配置入口。
    return Settings()  # 缺少数据库或签名密钥时直接抛出验证错误。
