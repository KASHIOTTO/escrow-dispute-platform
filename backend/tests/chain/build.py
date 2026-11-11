"""Compile the real contracts (MilestoneEscrow, JuryToken, JurorCourt) with Foundry for the live-chain tests.

FORGE_BIN / ANVIL_BIN override the binaries (default: from PATH). FORGE_SOLC optionally points forge at a local
solc 0.8.24 binary (offline machines); otherwise forge downloads the version pinned in contracts/foundry.toml.
"""
from __future__ import annotations
import json
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CONTRACTS = REPO / "contracts"


def forge_bin() -> str | None:
    return os.getenv("FORGE_BIN") or shutil.which("forge")


def anvil_bin() -> str | None:
    return os.getenv("ANVIL_BIN") or shutil.which("anvil")


def toolchain_available() -> bool:
    return bool(forge_bin() and anvil_bin() and (CONTRACTS / "lib/openzeppelin-contracts/contracts").is_dir())


@lru_cache(maxsize=1)
def build() -> dict[str, dict]:
    """{name: {"abi", "bytecode"}} for MilestoneEscrow, JuryToken and JurorCourt."""
    out = Path(tempfile.mkdtemp(prefix="pact-contracts-"))
    command = [forge_bin(), "build", "--root", str(CONTRACTS), "--out", str(out / "out"),
               "--cache-path", str(out / "cache"), "--skip", "test", "--skip", "script"]
    if os.getenv("FORGE_SOLC"):
        command += ["--offline", "--use", os.environ["FORGE_SOLC"]]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=600)
    artifacts = {}
    for name, source in (("MilestoneEscrow", "MilestoneEscrow"), ("JuryToken", "JurorCourt"),
                         ("JurorCourt", "JurorCourt")):
        data = json.loads((out / "out" / f"{source}.sol" / f"{name}.json").read_text())
        artifacts[name] = {"abi": data["abi"], "bytecode": data["bytecode"]["object"]}
    return artifacts
