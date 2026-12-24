import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


ENV_FIELDS = {
    "BASE_URL": "BASE_URL",
    "TEST_USERNAME": "TEST_USERNAME",
    "COMPANY_NAME": "COMPANY_NAME",
    "TEST_PASSWORD": "TEST_PWD",
    "TEST_CHANGE_PASSWORD": "TEST_CH_PWD",
}


@dataclass(frozen=True)
class Config:
    BASE_URL: str
    TEST_USERNAME: str
    TEST_PWD: str = field(repr=False)
    TEST_CH_PWD: str = field(repr=False)
    COMPANY_NAME: str = ""

def app_directory() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def env_path() -> Path:
    return app_directory() / os.getenv("ENV_FILE", ".env")


def split_login_account(username: str, company_name: str) -> tuple[str, str]:
    username, company_name = username.strip(), company_name.strip()
    account, _, domain = username.rpartition("@")
    if account.strip() and domain.strip():
        return account.strip(), company_name or domain.strip()
    return username, company_name


def env_defaults() -> dict[str, str]:
    values = dotenv_values(env_path())
    defaults = {key: os.environ.get(key, values.get(key) or "") for key in ENV_FIELDS}
    defaults["TEST_USERNAME"], defaults["COMPANY_NAME"] = split_login_account(
        defaults["TEST_USERNAME"], defaults["COMPANY_NAME"],
    )
    return defaults


def load_config() -> Config:
    load_dotenv(dotenv_path=env_path())
    settings = {name: os.environ[key] for key, name in ENV_FIELDS.items() if key != "COMPANY_NAME"}
    settings["TEST_USERNAME"], settings["COMPANY_NAME"] = split_login_account(
        settings["TEST_USERNAME"], os.environ.get("COMPANY_NAME", ""),
    )
    return Config(**settings)
