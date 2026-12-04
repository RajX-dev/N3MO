# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the PolyForm Noncommercial License 1.0.0.
# You may obtain a copy of the License at
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os
import pytest
import jwt
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient
from datetime import datetime, timedelta, timezone

from n3mo.api_server import app
from n3mo.license_validator import verify_license_key
from n3mo.api.marketplace import generate_license_jwt

client = TestClient(app)

# Test Cryptographic License Keys
def test_license_validator_fallback_free():
    # No key provided
    res = verify_license_key("")
    assert res["valid"] is False
    assert res["plan_type"] == "none"
    assert res["max_loc"] == 0

    # No configuration set in environment
    with patch.dict(os.environ, {}, clear=True):
        res = verify_license_key("some_jwt_token")
        assert res["valid"] is False
        assert res["plan_type"] == "none"
        assert "licensing configuration missing" in res["reason"]

def test_license_validator_hs256():
    secret = "my-test-secret"
    with patch.dict(os.environ, {"N3MO_LICENSE_SECRET": secret}, clear=True):
        # 1. Generate token
        token = generate_license_jwt(
            owner_name="TestOrg",
            plan_type="enterprise",
            max_loc=50000,
            duration_days=1
        )
        
        # 2. Verify token
        res = verify_license_key(token)
        assert res["valid"] is True
        assert res["plan_type"] == "enterprise"
        assert res["max_loc"] == 50000
        assert res["owner"] == "TestOrg"

def test_license_validator_expired():
    secret = "my-test-secret"
    with patch.dict(os.environ, {"N3MO_LICENSE_SECRET": secret}, clear=True):
        # Generate an already expired token
        token = generate_license_jwt(
            owner_name="ExpiredOrg",
            plan_type="enterprise",
            max_loc=-1,
            duration_days=-1 # Expired
        )
        
        res = verify_license_key(token)
        assert res["valid"] is False
        assert "expired" in res["reason"].lower()

# Test SaaS Auth Routing Endpoints
def test_saas_auth_login():
    with patch.dict(os.environ, {"GITHUB_CLIENT_ID": "mock_client_id", "JWT_SESSION_SECRET": "test_jwt_secret"}):
        resp = client.get("/api/auth/login", follow_redirects=False)
        assert resp.status_code == 307 # Temporary redirect
        assert "github.com/login/oauth/authorize" in resp.headers["location"]
        assert "client_id=mock_client_id" in resp.headers["location"]
        assert "state=" in resp.headers["location"]

@patch("urllib.request.urlopen")
@patch("n3mo.api.auth.upsert_user")
def test_saas_auth_callback(mock_upsert, mock_urlopen):
    # Mock token exchange response
    mock_token_resp = MagicMock()
    mock_token_resp.read.return_value = b'{"access_token": "gh_access_token_123"}'
    
    # Mock user profile response
    mock_profile_resp = MagicMock()
    mock_profile_resp.read.return_value = b'{"id": 9999, "login": "testuser", "email": "test@n3mo.com", "avatar_url": "http://avatar"}'
    
    mock_token_resp.__enter__.return_value = mock_token_resp
    mock_profile_resp.__enter__.return_value = mock_profile_resp
    mock_urlopen.side_effect = [mock_token_resp, mock_profile_resp]
    
    mock_upsert.return_value = {
        "id": "user-uuid-123",
        "github_id": 9999,
        "username": "testuser",
        "email": "test@n3mo.com",
        "avatar_url": "http://avatar",
        "created_at": datetime.now()
    }
    
    with patch.dict(os.environ, {
        "GITHUB_CLIENT_ID": "cid",
        "GITHUB_CLIENT_SECRET": "csec",
        "JWT_SESSION_SECRET": "test_jwt_secret"
    }):
        # Generate a valid signed JWT state token
        from n3mo.api.auth import _create_oauth_state_token
        valid_state = _create_oauth_state_token()
        
        resp = client.get(
            f"/api/auth/callback?code=mock_code&state={valid_state}",
            follow_redirects=False
        )
        assert resp.status_code == 307
        assert resp.headers["location"] == "/dashboard.html"
        
        # Verify session cookie is set
        assert "session" in resp.cookies
        session_cookie = resp.cookies["session"]
        
        # Decode session token to verify payload
        payload = jwt.decode(session_cookie, "test_jwt_secret", algorithms=["HS256"])
        assert payload["user_id"] == "user-uuid-123"

# Test Marketplace Webhook Integration Endpoints
@patch("n3mo.api.marketplace.check_rate_limit_db")
@patch("n3mo.api.marketplace.upsert_organization")
@patch("n3mo.api.marketplace.update_subscription")
@patch("n3mo.api.marketplace.save_license_key")
def test_marketplace_webhook_purchase_enterprise(mock_save_key, mock_update_sub, mock_upsert_org, mock_rate_limit):
    mock_rate_limit.return_value = True
    mock_upsert_org.return_value = {"id": "org-uuid-456"}
    mock_update_sub.return_value = {"status": "active"}
    
    payload = {
        "action": "purchased",
        "marketplace_purchase": {
            "account": {
                "id": 1122,
                "login": "EnterpriseOrg",
                "type": "Organization"
            },
            "plan": {
                "name": "enterprise"
            }
        }
    }
    
    with patch.dict(os.environ, {"N3MO_LICENSE_SECRET": "test_jwt_secret"}):
        resp = client.post("/github/marketplace/webhook", json=payload)
        assert resp.status_code == 200
        
        data = resp.json()
        assert data["status"] == "processed"
        assert data["plan"] == "enterprise"
        assert "license_message" in data
        
        mock_upsert_org.assert_called_once_with(github_id=1122, name="EnterpriseOrg")
        mock_update_sub.assert_called_once()
        mock_save_key.assert_called_once()

# Test RS256 Verification with Hardcoded Master Public Key
def test_license_validator_rs256():
    private_pem_path = os.path.join("secrets", "private.pem")
    if not os.path.exists(private_pem_path):
        pytest.skip("secrets/private.pem not available for RS256 test")

    with open(private_pem_path, "r", encoding="utf-8") as f:
        private_key = f.read()

    # Generate a signed RS256 token using the private key
    payload = {
        "owner": "EnterpriseClient",
        "plan_type": "enterprise",
        "max_loc": 250000,
        "iat": int(datetime.now(timezone.utc).timestamp()),
        "exp": int((datetime.now(timezone.utc) + timedelta(days=5)).timestamp())
    }

    token = jwt.encode(payload, private_key, algorithm="RS256")

    # Verify it using our validator which now contains the hardcoded master public key
    res = verify_license_key(token)
    assert res["valid"] is True
    assert res["plan_type"] == "enterprise"
    assert res["max_loc"] == 250000
    assert res["owner"] == "EnterpriseClient"


def test_sweep_expired_requires_valid_token():
    with patch.dict(os.environ, {"INTERNAL_SWEEP_TOKEN": "secret-sweep-token"}):
        resp = client.post("/api/internal/sweep-expired")
        assert resp.status_code == 401

        resp_bad = client.post(
            "/api/internal/sweep-expired",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp_bad.status_code == 401

        resp_legacy = client.post("/internal/sweep-expired")
        assert resp_legacy.status_code == 401


@patch("n3mo.api_server.clear_org_installation_id")
@patch("n3mo.api_server.revoke_github_installation")
@patch("n3mo.api_server.get_expired_github_installations")
@patch("n3mo.api_server.expire_overdue_subscriptions")
def test_sweep_expired_updates_overdue_and_revokes_installations(
    mock_expire, mock_get_installs, mock_revoke, mock_clear
):
    mock_expire.return_value = 3
    mock_get_installs.return_value = [111, 222]
    mock_revoke.side_effect = [True, False]

    with patch.dict(os.environ, {"INTERNAL_SWEEP_TOKEN": "secret-sweep-token"}):
        resp = client.post(
            "/api/internal/sweep-expired",
            headers={"Authorization": "Bearer secret-sweep-token"},
        )

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "success",
        "expired_count": 3,
        "revoked_count": 1,
    }
    mock_expire.assert_called_once()
    mock_get_installs.assert_called_once()
    mock_clear.assert_called_once_with(111)


@patch("n3mo.api_server.clear_org_installation_id")
@patch("n3mo.api_server.revoke_github_installation")
@patch("n3mo.api_server.get_expired_github_installations", return_value=[])
@patch("n3mo.api_server.expire_overdue_subscriptions", return_value=2)
def test_sweep_expired_legacy_route(
    mock_expire, mock_get_installs, mock_revoke, mock_clear
):
    with patch.dict(os.environ, {"INTERNAL_SWEEP_TOKEN": "secret-sweep-token"}):
        resp = client.post(
            "/internal/sweep-expired",
            headers={"Authorization": "Bearer secret-sweep-token"},
        )
    assert resp.status_code == 200
    assert resp.json() == {"status": "success", "expired_count": 2, "revoked_count": 0}


@patch("n3mo.saas_db.release_connection")
@patch("n3mo.saas_db.get_connection")
def test_expire_overdue_subscriptions_sql(mock_get_conn, mock_release_conn):
    from n3mo.saas_db import expire_overdue_subscriptions

    mock_cur = MagicMock()
    mock_cur.rowcount = 4
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_get_conn.return_value = mock_conn

    with patch.dict(os.environ, {"ADMIN_GITHUB_IDS": "42,99"}):
        count = expire_overdue_subscriptions()

    assert count == 4
    executed_sql, executed_params = mock_cur.execute.call_args[0]
    assert "UPDATE subscriptions" in executed_sql
    assert "SET status = 'expired'" in executed_sql
    assert "status IN ('trialing', 'active', 'past_due')" in executed_sql
    assert "expires_at < (NOW() AT TIME ZONE 'UTC')" in executed_sql
    assert sorted(executed_params[0]) == [42, 99]
    mock_conn.commit.assert_called_once()
    mock_release_conn.assert_called_once_with(mock_conn)


@patch("n3mo.saas_db.release_connection")
@patch("n3mo.saas_db.get_connection")
def test_get_subscription_auto_expires_overdue_trial(mock_get_conn, mock_release_conn):
    from n3mo.saas_db import get_subscription

    past_exp = datetime.now(timezone.utc) - timedelta(days=3)
    created_at = past_exp - timedelta(days=15)

    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = (
        "sub-123",
        "pro",
        "trialing",
        past_exp.replace(tzinfo=None),
        55555,
        created_at.replace(tzinfo=None),
        3,
        300000,
        100000,
        None,
        None,
        0,
        "2",
    )
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_get_conn.return_value = mock_conn

    with patch.dict(os.environ, {"ADMIN_GITHUB_IDS": ""}):
        sub = get_subscription("user-uuid-1", "user")

    assert sub["status"] == "expired"
    update_call = mock_cur.execute.call_args_list[1][0]
    assert "UPDATE subscriptions SET status = 'expired', updated_at = NOW()" in update_call[0]
    assert update_call[1] == ("sub-123",)
    mock_conn.commit.assert_called_once()
    mock_release_conn.assert_called_once_with(mock_conn)


def test_worker_recheck_allows_active_trial():
    import n3mo.worker as worker

    fake_sub = {
        "status": "trialing",
        "plan_type": "pro",
        "pricing_version": "2",
        "loc_per_repo_limit": 100000,
        "lines_of_code_limit": 300000,
        "repos_limit": 3,
    }
    with patch.dict(os.environ, {
        "TARGET_REPO": "owner/repo",
        "PR_NUMBER": "12",
        "USER_ID": "11111111-1111-1111-1111-111111111111",
    }), \
        patch("n3mo.worker.fetch_pr_details", return_value={
            "base": {"sha": "a" * 40, "repo": {"clone_url": "https://github.com/owner/repo.git"}},
            "head": {"sha": "b" * 40},
        }), \
        patch("n3mo.worker.checkout_repo", return_value="/tmp/repo"), \
        patch("n3mo.worker.subprocess.run"), \
        patch("n3mo.worker.get_changed_files", return_value=["app.py"]), \
        patch("n3mo.saas_db.get_subscription", return_value=fake_sub), \
        patch("n3mo.saas_db.check_and_track_repo", return_value=(True, "")) as mock_track, \
        patch("n3mo.worker.calculate_repo_loc", return_value=500), \
        patch("n3mo.worker.run_indexer_for_path") as mock_indexer, \
        patch("n3mo.worker.get_project_id", return_value="proj-1"), \
        patch("n3mo.worker.get_impact_for_changed_files", return_value={}), \
        patch("n3mo.worker.merge_impacts", return_value={}), \
        patch("n3mo.worker.format_impact_markdown", return_value="ok"), \
        patch("n3mo.worker.post_github_comment") as mock_comment:
        worker.main()

    mock_track.assert_called_once_with(
        user_id="11111111-1111-1111-1111-111111111111",
        repo_full_name="owner/repo",
        repos_limit=3,
        loc_count=500,
        total_loc_limit=300000,
    )
    assert mock_indexer.call_count == 2
    for c in mock_indexer.call_args_list:
        assert c.kwargs.get("clear_other_projects") is False
    mock_comment.assert_called_once()


def test_worker_blocks_when_repo_quota_exceeded():
    import n3mo.worker as worker

    fake_sub = {
        "status": "active",
        "plan_type": "standard",
        "pricing_version": "2",
        "loc_per_repo_limit": 30000,
        "lines_of_code_limit": 30000,
        "repos_limit": 1,
    }
    with patch.dict(os.environ, {
        "TARGET_REPO": "owner/second-repo",
        "PR_NUMBER": "7",
        "USER_ID": "11111111-1111-1111-1111-111111111111",
    }), \
        patch("n3mo.worker.fetch_pr_details", return_value={
            "base": {"sha": "a" * 40, "repo": {"clone_url": "https://github.com/owner/second-repo.git"}},
            "head": {"sha": "b" * 40},
        }), \
        patch("n3mo.worker.checkout_repo", return_value="/tmp/repo"), \
        patch("n3mo.worker.subprocess.run"), \
        patch("n3mo.worker.get_changed_files", return_value=["app.py"]), \
        patch("n3mo.saas_db.get_subscription", return_value=fake_sub), \
        patch("n3mo.saas_db.check_and_track_repo", return_value=(False, "Your plan allows up to 1 tracked repository.")), \
        patch("n3mo.worker.calculate_repo_loc", return_value=500), \
        patch("n3mo.worker.run_indexer_for_path") as mock_indexer, \
        patch("n3mo.worker.post_github_comment") as mock_comment:
        with pytest.raises(SystemExit) as exc:
            worker.main()
        assert exc.value.code == 0

    mock_indexer.assert_not_called()
    mock_comment.assert_called_once()
    assert "Plan Limit Reached" in mock_comment.call_args[0][2]


@patch("n3mo.saas_db.release_connection")
@patch("n3mo.saas_db.get_connection")
def test_update_repo_loc_upserts(mock_get_conn, mock_release_conn):
    from n3mo.saas_db import update_repo_loc

    mock_cur = MagicMock()
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_get_conn.return_value = mock_conn

    update_repo_loc("user-1", "owner/repo", 12345)

    sql, params = mock_cur.execute.call_args[0]
    assert "INSERT INTO saas_repo_tracking" in sql
    assert "ON CONFLICT (user_owner_id, repo_full_name)" in sql
    assert "DO UPDATE SET last_known_loc = EXCLUDED.last_known_loc" in sql
    assert params == ("user-1", "owner/repo", 12345)
    mock_conn.commit.assert_called_once()
    mock_release_conn.assert_called_once_with(mock_conn)


@patch("n3mo.saas_db.release_connection")
@patch("n3mo.saas_db.get_connection")
def test_check_and_track_repo_enforces_limits(mock_get_conn, mock_release_conn):
    from n3mo.saas_db import check_and_track_repo

    mock_cur = MagicMock()
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_get_conn.return_value = mock_conn

    # Already tracking 1 repo with 10,000 LOC; adding a 2nd with repos_limit=1 must fail
    mock_cur.fetchall.return_value = [("owner/repo-a", 10000)]
    allowed, reason = check_and_track_repo(
        user_id="user-1",
        repo_full_name="owner/repo-b",
        repos_limit=1,
        loc_count=5000,
        total_loc_limit=30000,
    )
    assert allowed is False
    assert "1 tracked repository" in reason

    # Updating existing repo within total_loc_limit succeeds
    mock_cur.reset_mock()
    mock_cur.fetchall.return_value = [("owner/repo-a", 10000)]
    allowed2, reason2 = check_and_track_repo(
        user_id="user-1",
        repo_full_name="owner/repo-a",
        repos_limit=1,
        loc_count=15000,
        total_loc_limit=30000,
    )
    assert allowed2 is True
    assert reason2 == ""
    last_sql, last_params = mock_cur.execute.call_args[0]
    assert "INSERT INTO saas_repo_tracking" in last_sql
    assert last_params == ("user-1", "owner/repo-a", 15000)


@patch("n3mo.saas_db.release_connection")
@patch("n3mo.saas_db.get_connection")
def test_get_subscription_applies_tier_defaults_for_admin(mock_get_conn, mock_release_conn):
    from n3mo.saas_db import get_subscription

    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [None, (999001,)]
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_get_conn.return_value = mock_conn

    with patch.dict(os.environ, {"ADMIN_GITHUB_IDS": "999001"}):
        sub = get_subscription("admin-uuid", "user")

    assert sub["plan_type"] == "enterprise"
    assert sub["status"] == "active"
    assert sub["repos_limit"] == -1
    assert sub["lines_of_code_limit"] == -1
    assert sub["loc_per_repo_limit"] == -1


def test_free_tier_and_restructured_pricing():
    from n3mo.pricing import PRICING_TIERS, TIER_ORDER, UNLIMITED

    assert TIER_ORDER[0] == "free"
    assert PRICING_TIERS["free"]["price_usd"] == 0
    assert PRICING_TIERS["free"]["price_in_cents"] == 0
    assert PRICING_TIERS["free"]["repos_limit"] == 1
    assert PRICING_TIERS["free"]["loc_per_repo"] == 150_000

    assert PRICING_TIERS["standard"]["price_usd"] == 15
    assert PRICING_TIERS["standard"]["loc_per_repo"] >= 300_000
    assert PRICING_TIERS["pro"]["price_usd"] == 49
    assert PRICING_TIERS["team_basic"]["price_usd"] == 149
    assert PRICING_TIERS["team_pro"]["price_usd"] == 299
    assert PRICING_TIERS["team_pro"]["repos_limit"] == UNLIMITED


@patch("n3mo.api_server.check_rate_limit")
def test_create_order_rejects_free_tier(_mock_rate_limit):
    from n3mo.api.auth import get_current_user_from_token

    app.dependency_overrides[get_current_user_from_token] = lambda: {
        "user_id": "11111111-1111-1111-1111-111111111111",
        "github_id": 12345,
    }
    try:
        resp = client.post("/api/billing/create-order", json={"tier_id": "free"})
        assert resp.status_code == 400
        assert "does not require paid checkout" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


@patch("n3mo.api_server.update_subscription")
@patch("n3mo.api_server.get_user_repo_loc_stats", return_value={"total_repos": 0, "per_repo": [], "total_loc": 0})
def test_activate_free_plan_endpoint(mock_loc_stats, mock_update_sub):
    from n3mo.api.auth import get_current_user_from_token

    mock_update_sub.return_value = {"plan_type": "free", "status": "active"}
    app.dependency_overrides[get_current_user_from_token] = lambda: {
        "user_id": "11111111-1111-1111-1111-111111111111",
        "github_id": 12345,
    }
    try:
        resp = client.post("/api/billing/activate-free")
        assert resp.status_code == 200
        assert resp.json()["subscription"]["plan_type"] == "free"
        mock_update_sub.assert_called_once_with(
            owner_id="11111111-1111-1111-1111-111111111111",
            owner_type="user",
            plan_type="free",
            status="active",
            expires_at=None,
            repos_limit=1,
            lines_of_code_limit=150_000,
            loc_per_repo_limit=150_000,
        )
    finally:
        app.dependency_overrides.clear()


def test_worker_allows_public_repo_free_forever():
    import n3mo.worker as worker

    with patch.dict(os.environ, {
        "TARGET_REPO": "owner/public-oss",
        "PR_NUMBER": "42",
        "USER_ID": "11111111-1111-1111-1111-111111111111",
    }), \
        patch("n3mo.worker.fetch_pr_details", return_value={
            "base": {"sha": "a" * 40, "repo": {"clone_url": "https://github.com/owner/public-oss.git", "private": False}},
            "head": {"sha": "b" * 40},
        }), \
        patch("n3mo.worker.checkout_repo", return_value="/tmp/repo"), \
        patch("n3mo.worker.subprocess.run"), \
        patch("n3mo.worker.get_changed_files", return_value=["app.py"]), \
        patch("n3mo.worker.calculate_repo_loc", return_value=800_000), \
        patch("n3mo.saas_db.check_and_track_repo") as mock_track, \
        patch("n3mo.worker.run_indexer_for_path") as mock_indexer, \
        patch("n3mo.worker.get_project_id", return_value="proj-1"), \
        patch("n3mo.worker.get_impact_for_changed_files", return_value={}), \
        patch("n3mo.worker.merge_impacts", return_value={}), \
        patch("n3mo.worker.format_impact_markdown", return_value="ok"), \
        patch("n3mo.worker.post_github_comment") as mock_comment:
        worker.main()

    mock_track.assert_not_called()
    assert mock_indexer.call_count == 2
    mock_comment.assert_called_once()



