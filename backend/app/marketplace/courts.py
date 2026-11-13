"""Court registry: one JurorCourt contract per group of categories.

A listing's category decides which court is named as the arbitrator of its agreements, so disputes about a logo
are judged by jurors who chose to stake in the design court, not the software court. Each court is a separate
deployment of contracts/src/JurorCourt.sol sharing one JuryToken; jurors stake in each court they want to serve.

Addresses default to the deterministic deployment order of contracts/script/Deploy.s.sol on a fresh Anvil chain
(deployer nonce 2, 3, 4, ...). Override with COURT_ADDRESSES="design=0x...,tech=0x..." on other networks.
"""
from __future__ import annotations
from dataclasses import dataclass
from web3 import Web3
from app.core.config import env_list
from app.marketplace import taxonomy


@dataclass(frozen=True)
class Court:
    key: str
    name: str
    description: str
    address: str

    @property
    def categories(self) -> list[taxonomy.Category]:
        return [c for c in taxonomy.CATEGORIES if c.court_key == self.key]


_DEFINITIONS: tuple[tuple[str, str, str, str], ...] = (
    ("design", "Design & Visual Arts Court",
     "Logos, illustration, branding, photography and other visual work.",
     "0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0"),
    ("tech", "Software & Data Court",
     "Websites, apps, smart contracts, AI and data work.",
     "0xCf7Ed3AccA5a467e9e704C703E8D87F634fB0Fc9"),
    ("media", "Video & Audio Court",
     "Video editing, animation, voice-over and music production.",
     "0xDc64a140Aa3E981100a9becA4E685f962f0cF6C9"),
    ("writing", "Writing & Marketing Court",
     "Copy, articles, translation and marketing campaigns.",
     "0x5FC8d32690cc91D4c39d9d3abcBD16989F875707"),
    ("business", "Business & Finance Court",
     "Business services, finance, consulting and coaching.",
     "0x0165878A594ca255338adfa4d48449f69242Eb8F"),
)
DEFAULT_COURT_KEY = "business"


def courts() -> list[Court]:
    overrides: dict[str, str] = {}
    for item in env_list("COURT_ADDRESSES"):
        key, _, address = item.partition("=")
        if key.strip() and Web3.is_address(address.strip()):
            overrides[key.strip()] = address.strip()
    return [Court(key, name, description, Web3.to_checksum_address(overrides.get(key, address)))
            for key, name, description, address in _DEFINITIONS]


def court(key: str | None) -> Court | None:
    return next((c for c in courts() if c.key == key), None)


def court_by_address(address: str | None) -> Court | None:
    if not address:
        return None
    wanted = address.lower()
    return next((c for c in courts() if c.address.lower() == wanted), None)


def court_for_category(category_slug: str | None) -> Court:
    found = taxonomy.category(category_slug)
    return court(found.court_key if found else DEFAULT_COURT_KEY) or courts()[-1]


def court_addresses() -> list[str]:
    return [c.address for c in courts()]
