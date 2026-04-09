"""
Configuration manager — stores settings in ~/Library/Application Support/Autofatture/config.json
"""
import json
import os
import platform

REQUIRED_KEYS = ("gemini_api_key", "fic_api_key", "fic_account_id")
DEFAULT_MODEL = "gemini-2.5-pro"


def get_config_dir() -> str:
    if platform.system() == "Darwin":
        return os.path.expanduser("~/Library/Application Support/Autofatture")
    return os.path.expanduser("~/.autofatture")


def get_config_path() -> str:
    return os.path.join(get_config_dir(), "config.json")


def load_config() -> dict | None:
    path = get_config_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def save_config(data: dict) -> None:
    config_dir = get_config_dir()
    os.makedirs(config_dir, exist_ok=True)
    path = get_config_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def is_configured() -> bool:
    cfg = load_config()
    if not cfg:
        return False
    return all(cfg.get(k) for k in REQUIRED_KEYS)
