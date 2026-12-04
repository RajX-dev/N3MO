# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the PolyForm Noncommercial License 1.0.0.
# You may obtain a copy of the License at
# https://polyformproject.org/licenses/noncommercial/1.0.0

"""
Central pricing constants and tier definitions for N3MO SaaS.

All pricing, limits, and feature lists are defined here as the single
source of truth.  Every other module (API server, webhook handler,
frontend data endpoints) must import from this module instead of
hardcoding values.
"""

from __future__ import annotations

import datetime
from typing import Optional

# ---------------------------------------------------------------------------
# Tier definitions
# ---------------------------------------------------------------------------

TRIAL_DAYS = 15
UNLIMITED = -1

PRICING_TIERS: dict[str, dict] = {
    "free": {
        "id": "free",
        "name": "Free Plan",
        "price_usd": 0,
        "price_in_cents": 0,
        "repos_limit": 1,
        "loc_per_repo": 150_000,
        "max_total_loc": 150_000,
        "billing_cycle_days": 30,
        "features": [
            "Unlimited public GitHub repos",
            "1 private repository",
            "Up to 150K lines of code (private)",
            "Real-time PR Impact Analysis",
            "Built-in MCP Server for AI Agents",
            "Community support",
        ],
    },
    "standard": {
        "id": "standard",
        "name": "Standard Plan",
        "price_usd": 15,
        "price_in_cents": 1500,
        "repos_limit": 3,
        "loc_per_repo": 300_000,
        "max_total_loc": 900_000,
        "billing_cycle_days": 30,
        "features": [
            "Unlimited public GitHub repos",
            "Up to 3 private repositories",
            "Up to 300K lines of code per repo",
            "Real-time PR Impact Analysis",
            "Interactive Dependency Graph",
            "Built-in MCP Server for AI Agents",
        ],
    },
    "pro": {
        "id": "pro",
        "name": "Pro Plan",
        "price_usd": 49,
        "price_in_cents": 4900,
        "repos_limit": 10,
        "loc_per_repo": 500_000,
        "max_total_loc": 5_000_000,
        "billing_cycle_days": 30,
        "features": [
            "Up to 10 private repositories",
            "Up to 500K lines of code per repo",
            "Everything in Standard",
            "Priority indexing queue",
            "Multi-repo dashboard",
            "Email & community support",
        ],
    },
    "team_basic": {
        "id": "team_basic",
        "name": "Team Plan",
        "price_usd": 149,
        "price_in_cents": 14900,
        "repos_limit": 25,
        "loc_per_repo": 1_000_000,
        "max_total_loc": UNLIMITED,
        "billing_cycle_days": 30,
        "features": [
            "Up to 25 private repositories",
            "Up to 1M lines of code per repo",
            "Unlimited developer seats (no seat tax)",
            "Monorepo & Org support",
            "Priority SLA support",
        ],
    },
    "team_pro": {
        "id": "team_pro",
        "name": "Scale Plan",
        "price_usd": 299,
        "price_in_cents": 29900,
        "repos_limit": UNLIMITED,
        "loc_per_repo": 2_000_000,
        "max_total_loc": UNLIMITED,
        "billing_cycle_days": 30,
        "features": [
            "Unlimited private repositories",
            "Up to 2M lines of code per repo",
            "Unlimited developer seats (no seat tax)",
            "Custom webhooks & Org RBAC",
            "Priority SLA support",
        ],
    },
    "enterprise": {
        "id": "enterprise",
        "name": "Enterprise Plan",
        "price_usd": None,
        "price_in_cents": None,
        "repos_limit": UNLIMITED,
        "loc_per_repo": UNLIMITED,
        "max_total_loc": UNLIMITED,
        "billing_cycle_days": 30,
        "features": [
            "Unlimited repos",
            "Unlimited lines of code",
            "Everything in Scale",
            "Commercial / OEM License included",
            "SSO / SAML authentication & Audit logs",
            "Self-hosted / air-gapped Offline JWT",
            "Dedicated Support Engineer & Custom SLA",
        ],
    },
}

# Ordered list of tier IDs from lowest to highest for upgrade suggestions.
TIER_ORDER: list[str] = ["free", "standard", "pro", "team_basic", "team_pro", "enterprise"]

# ---------------------------------------------------------------------------
# Razorpay configuration
# ---------------------------------------------------------------------------

RAZORPAY_CONFIG: dict[str, object] = {
    "currency": "USD",
    "timeout": 900,  # 15 minutes to complete payment
    "tier_descriptions": {
        "standard": "N3MO Standard Plan - 1 Month",
        "pro": "N3MO Pro Plan - 1 Month",
        "team_basic": "N3MO Team Plan - 1 Month",
        "team_pro": "N3MO Scale Plan - 1 Month",
    },
}

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def get_tier(tier_id: str) -> Optional[dict]:
    """Return the tier definition for *tier_id*, or ``None``."""
    return PRICING_TIERS.get(tier_id)


def get_tier_for_upgrade(total_loc: int, repo_count: int) -> Optional[str]:
    """Return the cheapest tier that supports *total_loc* and *repo_count*.

    Returns ``None`` if no tier can accommodate the requirements (should
    not happen with the current tiers, but guards against future changes).
    """
    for tier_id in TIER_ORDER:
        tier = PRICING_TIERS[tier_id]
        if (tier["repos_limit"] == UNLIMITED or repo_count <= tier["repos_limit"]) and \
           (tier["max_total_loc"] == UNLIMITED or total_loc <= tier["max_total_loc"]):
            return tier_id
    return None


def calculate_upgrade_bonus_days(current_expires_at: Optional[datetime.datetime]) -> int:
    """Return the number of remaining days on an existing plan.

    If the subscription is already expired or *current_expires_at* is
    ``None``, returns ``0``.
    """
    if current_expires_at is None:
        return 0

    now = datetime.datetime.now(datetime.timezone.utc)

    # Ensure timezone awareness by defaulting to UTC if naive
    if current_expires_at.tzinfo is None:
        current_expires_at = current_expires_at.replace(tzinfo=datetime.timezone.utc)

    exp_utc = current_expires_at.astimezone(datetime.timezone.utc)
    remaining = (exp_utc - now).days
    return max(remaining, 0)


def validate_eligibility(
    tier_id: str,
    repo_count: int,
    per_repo_locs: list[int],
) -> tuple[bool, str]:
    """Check whether a user's codebase fits within *tier_id* limits.

    Parameters
    ----------
    tier_id:
        The tier the user wants to purchase.
    repo_count:
        Number of repositories the user has connected.
    per_repo_locs:
        LOC count for each connected repository.

    Returns
    -------
    (is_eligible, error_message)
        ``(True, "")`` when the user qualifies, otherwise
        ``(False, "<human-readable reason>")`` with a suggestion.
    """
    if repo_count < 0 or not isinstance(per_repo_locs, list):
        return False, "Invalid input"

    if len(per_repo_locs) != repo_count:
        return False, "LOC list size mismatch"

    if any(loc < 0 for loc in per_repo_locs):
        return False, "Negative LOC not allowed"

    tier = get_tier(tier_id)
    if tier is None:
        return False, f"Unknown tier: '{tier_id}'."

    # Check repo limit
    if tier["repos_limit"] != UNLIMITED and repo_count > tier["repos_limit"]:
        suggested = get_tier_for_upgrade(sum(per_repo_locs), repo_count)
        suggestion = f" Consider the {PRICING_TIERS[suggested]['name']}." if suggested else ""
        return (
            False,
            f"The {tier['name']} supports up to {tier['repos_limit']} "
            f"repositories, but you have {repo_count}.{suggestion}",
        )

    # Check per-repo LOC limit
    if tier["loc_per_repo"] != UNLIMITED:
        for loc in per_repo_locs:
            if loc > tier["loc_per_repo"]:
                suggested = get_tier_for_upgrade(sum(per_repo_locs), repo_count)
                suggestion = f" Consider the {PRICING_TIERS[suggested]['name']}." if suggested else ""
                return (
                    False,
                    f"One of your repositories has {loc:,} lines of code, "
                    f"which exceeds the {tier['name']} limit of "
                    f"{tier['loc_per_repo']:,} per repo.{suggestion}",
                )

    # Check total LOC cap
    total_loc = sum(per_repo_locs)
    if tier["max_total_loc"] != UNLIMITED and total_loc > tier["max_total_loc"]:
        suggested = get_tier_for_upgrade(total_loc, repo_count)
        suggestion = f" Consider the {PRICING_TIERS[suggested]['name']}." if suggested else ""
        return (
            False,
            f"Your total codebase is {total_loc:,} lines, which exceeds "
            f"the {tier['name']} cap of {tier['max_total_loc']:,}.{suggestion}",
        )

    return True, ""
