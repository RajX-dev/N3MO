import os
import sys
import logging
import subprocess
import urllib.request
import urllib.error
import json
import traceback
import re
import uuid

from n3mo.core.core_engine import (
    checkout_repo, 
    get_changed_files, 
    calculate_repo_loc, 
    get_project_id,
    get_impact_for_changed_files,
    merge_impacts,
    format_impact_markdown,
    post_github_comment
)
from n3mo.core.run_indexer import run_indexer_for_path
from n3mo.pricing import PRICING_TIERS

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
logger = logging.getLogger("n3mo.worker")


def fetch_pr_details(repo_full_name: str, pr_number: str) -> dict:
    """Fetch PR metadata from the GitHub API."""
    github_pat = os.getenv("GITHUB_PAT")
    if not github_pat:
        raise ValueError("Missing GITHUB_PAT environment variable — cannot authenticate with GitHub API.")

    url = f"https://api.github.com/repos/{repo_full_name}/pulls/{pr_number}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {github_pat}",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "N3MO-Worker"
        }
    )
    
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise ValueError(f"GitHub API returned error: {e.code} {e.reason}")
    except urllib.error.URLError as e:
        raise ValueError(f"Failed to connect to GitHub API: {e.reason}")


def _get_plan_quotas(plan_type: str, sub: dict | None = None) -> dict:
    """Return effective repo and LOC quotas for *plan_type* using subscription values or PRICING_TIERS."""
    tier = PRICING_TIERS.get(plan_type)
    plan_name = f"SaaS {tier['name']}" if tier else f"SaaS {plan_type.capitalize()}"

    per_repo_loc = sub.get("loc_per_repo_limit") if sub else None
    if per_repo_loc is None and tier:
        per_repo_loc = tier["loc_per_repo"]

    total_loc = sub.get("lines_of_code_limit") if sub else None
    if total_loc is None and tier:
        total_loc = tier["max_total_loc"]

    repos_limit = sub.get("repos_limit") if sub else None
    if repos_limit is None and tier:
        repos_limit = tier["repos_limit"]

    return {
        "plan_name": plan_name,
        "per_repo_loc": 0 if per_repo_loc is None else int(per_repo_loc),
        "total_loc": 0 if total_loc is None else int(total_loc),
        "repos_limit": 0 if repos_limit is None else int(repos_limit),
    }


def _get_plan_limits(plan_type: str, sub: dict | None = None) -> tuple[int, str]:
    """Return (max_loc_per_repo, plan_name) for a given plan type based on subscription data."""
    quotas = _get_plan_quotas(plan_type, sub)
    return (quotas["per_repo_loc"], quotas["plan_name"])


def main():
    target_repo = os.getenv("TARGET_REPO")
    pr_number = os.getenv("PR_NUMBER")
    user_id = os.getenv("USER_ID")
    installation_id = os.getenv("INSTALLATION_ID")
    
    if not target_repo or not pr_number:
        logger.error("Missing TARGET_REPO or PR_NUMBER in environment")
        sys.exit(1)
        
    if not re.match(r'^[a-zA-Z0-9\-_]+/[a-zA-Z0-9\-_\.]+$', target_repo):
        logger.error("Invalid TARGET_REPO format")
        sys.exit(1)
        
    if not re.match(r'^[0-9]+$', pr_number):
        logger.error("Invalid PR_NUMBER format")
        sys.exit(1)
        
    if user_id:
        if not re.match(r'^[0-9]+$', user_id):
            try:
                uuid.UUID(user_id)
            except ValueError:
                logger.error("Invalid USER_ID format")
                sys.exit(1)
                
    if installation_id and not re.match(r'^[0-9]+$', installation_id):
        logger.error("Invalid INSTALLATION_ID format")
        sys.exit(1)
    
    logger.info("🚀 N3MO CORE ENGINE WAKING UP")
    logger.info(f"Target Repository: {target_repo}")
    logger.info(f"Pull Request: #{pr_number}")
    logger.info(f"User ID: {user_id}")
    
    try:
        # 1. Fetch PR details
        logger.info("Fetching PR details from GitHub API...")
        pr_details = fetch_pr_details(target_repo, pr_number)
        
        base_sha = pr_details.get("base", {}).get("sha")
        head_sha = pr_details.get("head", {}).get("sha")
        base_repo = pr_details.get("base", {}).get("repo", {})
        clone_url = base_repo.get("clone_url")
        is_public_repo = base_repo.get("private") is False
        
        if not base_sha or not head_sha or not clone_url:
            raise ValueError("Could not retrieve SHA or clone URL from PR details")
            
        if not re.match(r'^[0-9a-f]{40}$', base_sha):
            raise ValueError(f"Invalid base_sha: {base_sha}")
        if not re.match(r'^[0-9a-f]{40}$', head_sha):
            raise ValueError(f"Invalid head_sha: {head_sha}")
        if not clone_url.startswith(("https://", "git@")):
            raise ValueError(f"Suspicious URL: {clone_url}")
            
        # 2. Checkout base_sha and fetch PR ref
        logger.info(f"Checking out base commit: {base_sha}")
        repo_dir = checkout_repo(clone_url, target_repo, base_sha)
        
        logger.info(f"Fetching PR #{pr_number} commits...")
        subprocess.run(
            ["git", "fetch", "origin", f"pull/{pr_number}/head:pr-{pr_number}"],
            cwd=repo_dir, check=True, timeout=300
        )
        
        # 3. Determine changed files
        logger.info("Determining changed files...")
        changed_files = get_changed_files(repo_dir, base_sha, head_sha)
        logger.info(f"Changed files: {changed_files}")
        
        if not changed_files:
            logger.info("No code files changed in this PR — nothing to analyze.")
            safe_msg = (
                "### ◈ N3MO Pull Request Impact Analysis\n\n"
                "✅ No code files were changed in this PR — nothing to analyze."
            )
            post_github_comment(target_repo, int(pr_number), safe_msg, installation_id)
            sys.exit(0)
            
        if len(changed_files) > 1000:
            raise ValueError("Too many changed files to analyze (>1000)")
            
        if any(".." in f for f in changed_files):
            raise ValueError("Path traversal detected in changed files list")

        # 4. Subscription & plan check (BEFORE expensive LOC calculation)
        max_loc = 0  # Default (deny if unknown)
        plan_name = "SaaS None"
        repos_limit = 0
        total_loc_limit = 0

        if is_public_repo:
            max_loc = -1
            plan_name = "SaaS Free (Public OSS)"
            repos_limit = -1
            total_loc_limit = -1
            logger.info(f"Public repository detected ({target_repo}) — free OSS tier active.")
        elif user_id:
            from n3mo.saas_db import get_subscription
            sub = get_subscription(user_id, "user")
            sub_status = sub.get("status", "unknown")
            plan_type = str(sub.get("plan_type") or "none")

            if sub_status in ("active", "trialing"):
                quotas = _get_plan_quotas(plan_type, sub)
                max_loc = quotas["per_repo_loc"]
                plan_name = quotas["plan_name"]
                repos_limit = quotas["repos_limit"]
                total_loc_limit = quotas["total_loc"]
            else:
                max_loc = 0
                logger.warning(f"Subscription {sub_status} for user {user_id} (plan: {plan_type})")
                expired_msg = (
                    f"### ⚠️ N3MO Subscription Expired\n\n"
                    f"Your **{plan_type.capitalize()}** plan has expired. "
                    f"N3MO cannot run PR impact analysis without an active subscription.\n\n"
                    f"To re-enable PR checks:\n"
                    f"1. **Renew or switch to the Free plan** on the [N3MO dashboard](https://n3mo.shop)\n"
                    f"2. Or configure a **Self-Hosted N3MO** instance on your own infrastructure\n\n"
                    f"*If you've already renewed, it may take a few minutes to sync.*"
                )
                post_github_comment(target_repo, int(pr_number), expired_msg, installation_id)
                logger.info("Exited early — subscription not active.")
                sys.exit(0)

        # 5. LOC calculation and enforcement

        # 6. Calculate LOC and enforce limits
        # We calculate the real lines of code here. If `total_lines` exceeds the `max_loc`
        # for their specific SaaS tier, we instruct them to upgrade and abort the heavy processing.
        # We run calculate_repo_loc in a subprocess with a timeout if needed, but since it's a synchronous
        # python function we can't easily timeout unless we use multiprocessing or concurrent.futures.
        # Let's use concurrent.futures to wrap it with a timeout.
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(calculate_repo_loc, repo_dir)
            try:
                total_lines = future.result(timeout=60) # 60 seconds max
            except concurrent.futures.TimeoutError:
                raise ValueError("Repository too large to analyze within time limits.")
        
        if max_loc > 0 and total_lines > max_loc:
            logger.warning(f"LOC limit exceeded for {target_repo}: {total_lines} LOC (Limit: {max_loc} for {plan_name})")
            warning_msg = (
                f"### ⚠️ N3MO Tier Limit Reached ({plan_name})\n\n"
                f"This repository contains **{total_lines:,} lines of code**, which exceeds N3MO's limit of **{max_loc:,} lines** for this plan.\n\n"
                f"To enable PR checks on this repository, please:\n"
                f"1. **Upgrade your plan** on our SaaS platform to activate a Pro or Enterprise subscription, or\n"
                f"2. Configure your own **Self-Hosted N3MO Enterprise edition** on your private infrastructure.\n\n"
                f"*Already upgraded? Make sure your payment is active in the dashboard.*"
            )
            post_github_comment(target_repo, int(pr_number), warning_msg, installation_id)
            logger.info("✅ Exited early due to LOC limit.")
            sys.exit(0)
        
        # Re-check subscription after LOC calculation and track repo / total LOC quotas
        if user_id and not is_public_repo:
            from n3mo.saas_db import get_subscription, check_and_track_repo
            sub = get_subscription(user_id, "user")
            if not sub or sub.get("status") not in ("active", "trialing"):
                logger.warning(f"Subscription became inactive during processing for user {user_id}")
                sys.exit(0)

            allowed, limit_reason = check_and_track_repo(
                user_id=user_id,
                repo_full_name=target_repo,
                repos_limit=repos_limit,
                loc_count=total_lines,
                total_loc_limit=total_loc_limit,
            )
            if not allowed:
                logger.warning(f"Plan quota exceeded for user {user_id} on {target_repo}: {limit_reason}")
                quota_msg = (
                    f"### ⚠️ N3MO Plan Limit Reached ({plan_name})\n\n"
                    f"{limit_reason}\n\n"
                    f"To analyze this repository, please upgrade your plan on the [N3MO dashboard](https://n3mo.shop)."
                )
                post_github_comment(target_repo, int(pr_number), quota_msg, installation_id)
                logger.info("✅ Exited early due to repository/total-LOC quota.")
                sys.exit(0)
        
        # 7. Index base commit and get impacts
        logger.info("Indexing base commit...")
        run_indexer_for_path(repo_dir, clear_other_projects=False)
        
        project_id = get_project_id(repo_dir)
        if not project_id:
            raise ValueError(
                f"Indexer did not create a project entry for {repo_dir}. "
                "This usually means no parseable source files were found."
            )

        base_impacts = get_impact_for_changed_files(project_id, changed_files)
        
        # 8. Checkout head_sha and index
        logger.info(f"Checking out head commit: {head_sha}")
        checkout_repo(clone_url, target_repo, head_sha)
        
        logger.info("Indexing head commit...")
        run_indexer_for_path(repo_dir, clear_other_projects=False)
        
        head_impacts = get_impact_for_changed_files(project_id, changed_files)
        
        # 9. Compare impacts
        logger.info("Calculating AST blast radius...")
        merged_impacts = merge_impacts(base_impacts, head_impacts)
        
        # 10. Format and post report
        markdown_report = format_impact_markdown(merged_impacts, target_repo, int(pr_number), total_lines)
        
        logger.info("Posting report to GitHub PR...")
        post_github_comment(target_repo, int(pr_number), markdown_report, installation_id)
        
        logger.info("✅ N3MO Core Engine finished successfully!")
        
    except Exception as e:  # noqa: BLE001
        logger.error(f"Core Engine Pipeline Failed: {e}")
        logger.error(traceback.format_exc())
        
        # Post error to PR so the user knows it failed
        error_id = str(uuid.uuid4())[:8]
        try:
            error_md = f"### ⚠️ N3MO Core Engine Failed\n\nAn internal error occurred during AST analysis (Error ID: `{error_id}`). Please contact support."
            post_github_comment(target_repo, int(pr_number), error_md, installation_id)
        except Exception as post_err:  # noqa: BLE001
            logger.error(f"Failed to post error comment to PR: {post_err}")
        sys.exit(1)

if __name__ == "__main__":
    main()
