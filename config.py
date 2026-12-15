import os
from dotenv import load_dotenv

load_dotenv(override=True)


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-key")
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_USER = os.getenv("DB_USER", "root")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "outbreak_ews")
    MODEL_DIR = os.path.join(os.path.dirname(__file__), "ml", "artifacts")
    ADMIN_SECRET_TOKEN = os.getenv("ADMIN_SECRET_TOKEN", "")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024   # reject uploads over 5 MB