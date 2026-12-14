import os
import secrets


class Config:

    SECRET_KEY = os.environ.get(
        "SECRET_KEY",
        secrets.token_hex(32)
    )

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "sqlite:///attendance.db"
    )

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")