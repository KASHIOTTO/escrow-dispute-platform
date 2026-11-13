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


# ------------------------------------------------------------------------------------------- deployment
# Defaults are the deterministic addresses of contracts/script/Deploy.s.sol on a fresh Anvil chain.
DEFAULT_ESCROW_ADDRESS = "0x5FbDB2315678afecb367f032d93F642f64180aa3"
DEFAULT_JURY_TOKEN_ADDRESS = "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512"


def chain_id() -> int:
    return env_int("CHAIN_ID", 31337)


def escrow_address() -> str:
    return env_str("ESCROW_CONTRACT_ADDRESS") or DEFAULT_ESCROW_ADDRESS


def jury_token_address() -> str:
    return env_str("JURY_TOKEN_ADDRESS") or DEFAULT_JURY_TOKEN_ADDRESS


def rpc_url() -> str:
    return env_str("RPC_URL", "http://localhost:8545")


def demo_mode() -> bool:
    """Local demo conveniences (one-click demo accounts). Never enable on a public deployment."""
    return env_bool("DEMO_MODE", False)
