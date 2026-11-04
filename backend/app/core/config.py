"""应用配置：从环境变量 / .env 读取。"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "POI云图·银行小区信息采集与查询系统"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    DATABASE_URL: str = "postgresql://postgres:postgres@localhost:5432/messagehub"

    # 高德地图开放平台（POI 抓取）
    AMAP_KEY: str = ""
    AMAP_CITY: str = "深圳"  # 默认抓取城市，可扩展

    SECRET_KEY: str = "change-me-in-production"


settings = Settings()
