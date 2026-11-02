"""Runtime configuration read from environment variables (see the repository-root .env.example)."""
import os


def env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def env_int_list(name: str, default: str = "") -> list[int]:
    return [int(item) for item in env_list(name, default)]


def env_int_map(name: str, default: str = "") -> dict[int, str]:
    """Parse "0:General Court,1:Software Development Subcourt" into {0: "...", 1: "..."}."""
    mapping: dict[int, str] = {}
    for item in env_list(name, default):
        key, _, value = item.partition(":")
        if key.strip().isdigit() and value.strip():
            mapping[int(key)] = value.strip()
    return mapping
