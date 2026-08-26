import json
import secrets
from pathlib import Path
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = DATA_DIR / "app.db"

DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)
(UPLOAD_DIR / "products").mkdir(exist_ok=True)


DEFAULT_AI_JURORS = [
    {
        "persona": "finance",
        "display_name": "💰 财务委员",
        "model_name": "qwen3:8b",
        "personality": "极度关注价格和性价比，对高价商品天然警惕，喜欢用成本摊销和折旧来说事。",
    },
    {
        "persona": "practical",
        "display_name": "🛠️ 实用委员",
        "model_name": "gpt-oss:20b",
        "personality": "只关心是否真的有用，讨厌为面子或冲动付费，重视现有设备的替代能力。",
    },
    {
        "persona": "consumer",
        "display_name": "🔥 消费委员",
        "model_name": "gemma3:4b",
        "personality": "喜欢新装备，只要理由说得过去就支持购买，认为人生苦短应该对自己好一点。",
    },
]


def parse_ai_jurors(value: str):
    """从环境变量字符串解析 AI 委员配置，失败时返回默认配置。"""
    if not value:
        return DEFAULT_AI_JURORS
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list) and parsed:
            return parsed
    except json.JSONDecodeError:
        pass
    return DEFAULT_AI_JURORS


class Settings(BaseSettings):
    SECRET_KEY: str = secrets.token_urlsafe(32)
    APP_NAME: str = "购物审批委员会"
    DEBUG: bool = False
    SESSION_COOKIE_NAME: str = "session_id"
    SESSION_MAX_AGE: int = 60 * 60 * 24 * 7  # 7 days
    DATABASE_URL: str = f"sqlite:///{DB_PATH}"
    UPLOAD_DIR: Path = UPLOAD_DIR
    MAX_IMAGE_SIZE: int = 10 * 1024 * 1024  # 10 MB
    APPROVAL_THRESHOLD: int = 1

    # AI 陪审团配置
    AI_BASE_URL: str = "http://127.0.0.1:11434/v1"
    AI_API_KEY: str = ""
    AI_TIMEOUT: int = 120
    AI_JURY_ENABLED: bool = True
    AI_MOCK_MODE: bool = False
    AI_JSON_SCHEMA_MODE: bool = True
    AI_JURORS: str = ""  # JSON 字符串，空则使用 DEFAULT_AI_JURORS

    # AI 陪审团备用 API 配置（当主服务不可用时自动切换）
    AI_FALLBACK_ENABLED: bool = True
    AI_FALLBACK_BASE_URL: str = ""  # 例如 https://api.deepseek.com/v1
    AI_FALLBACK_API_KEY: str = ""
    AI_FALLBACK_MODEL: str = ""  # 备用模型名，例如 deepseek-chat
    AI_FALLBACK_TIMEOUT: int = 60
    AI_FALLBACK_JSON_SCHEMA_MODE: bool = False

    # Web Push / VAPID 配置
    VAPID_PRIVATE_KEY_PATH: Path = DATA_DIR / "vapid_private.pem"
    VAPID_PUBLIC_KEY_PATH: Path = DATA_DIR / "vapid_public.pem"
    VAPID_CLAIMS_SUB: str = "mailto:admin@example.com"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
