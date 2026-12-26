"""Single place that loads .env. CLIs call load_env(); tests load it in tests/conftest.py."""
from pathlib import Path

from dotenv import load_dotenv


def load_env() -> None:
    load_dotenv(Path(__file__).resolve().parent / ".env")
