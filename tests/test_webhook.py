# Copyright (C) 2026 Raj shekhar
#
# This file is part of N3MO.
# N3MO is licensed under the PolyForm Noncommercial License 1.0.0.
# You may obtain a copy of the License at
# https://polyformproject.org/licenses/noncommercial/1.0.0

import os
import hmac
import hashlib
import json
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from n3mo.api.webhook_handler import app

client = TestClient(app)

def test_webhook_disabled_locally():
    with patch.dict(os.environ, {"N3MO_SAAS_MODE": "false"}):
        resp = client.post(
            "/webhook",
            json={"action": "opened"},
            headers={"X-GitHub-Event": "pull_request"}
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "error"
        assert "SaaS-exclusive feature" in data.get("message")

def test_webhook_signature_required():
    with patch("n3mo.api.webhook_handler.GITHUB_WEBHOOK_SECRET", "my_secret"), \
         patch.dict(os.environ, {"N3MO_SAAS_MODE": "true"}):
         
        # Without signature, should be 401
        resp = client.post("/webhook", json={"action": "opened"}, headers={"X-GitHub-Event": "pull_request"})
        assert resp.status_code == 401

        # With bad signature, should be 401
        resp = client.post(
            "/webhook",
            json={"action": "opened"},
            headers={
                "X-GitHub-Event": "pull_request",
                "X-Hub-Signature-256": "sha256=invalid_hash"
            }
        )
        assert resp.status_code == 401

        # With correct signature, should proceed
        payload = {"action": "opened"}
        payload_bytes = json.dumps(payload).encode()
        correct_hash = hmac.new(b"my_secret", payload_bytes, hashlib.sha256).hexdigest()
        
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_urlopen.return_value.__enter__.return_value = MagicMock()
            with patch.dict(os.environ, {"GITHUB_PAT": "mock_pat"}):
                resp = client.post(
                    "/webhook",
                    content=payload_bytes,
                    headers={
                        "X-GitHub-Event": "pull_request",
                        "Content-Type": "application/json",
                        "X-Hub-Signature-256": f"sha256={correct_hash}"
                    }
                )
            assert resp.status_code == 200
            mock_urlopen.assert_called_once()

def test_webhook_ignores_other_events():
    with patch("n3mo.api.webhook_handler.GITHUB_WEBHOOK_SECRET", "my_secret"), \
         patch.dict(os.environ, {"N3MO_SAAS_MODE": "true"}):
         
        payload = {"action": "created"}
        payload_bytes = json.dumps(payload).encode()
        correct_hash = hmac.new(b"my_secret", payload_bytes, hashlib.sha256).hexdigest()
        
        resp = client.post(
            "/webhook",
            content=payload_bytes,
            headers={
                "X-GitHub-Event": "issues",
                "Content-Type": "application/json",
                "X-Hub-Signature-256": f"sha256={correct_hash}"
            }
        )
        assert resp.status_code == 200
        assert "ignored" in resp.json().get("message")


def test_webhook_ping_tracks_repository():
    secret = "user_secret_123"
    payload = {
        "zen": "Design for failure.",
        "repository": {
            "full_name": "alice/my-app",
            "owner": {"id": 42, "login": "alice", "type": "User"},
        },
    }
    payload_bytes = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), payload_bytes, hashlib.sha256).hexdigest()

    with patch.dict(os.environ, {"N3MO_SAAS_MODE": "true"}), \
         patch("n3mo.api.webhook_handler.get_user_by_github_id", return_value={"id": "user-uuid-1", "webhook_secret": secret}), \
         patch("n3mo.api.webhook_handler.get_subscription", return_value={"status": "trialing", "repos_limit": 3}), \
         patch("n3mo.api.webhook_handler.check_and_track_repo", return_value=(True, "")) as mock_track:
        resp = client.post(
            "/webhook",
            content=payload_bytes,
            headers={
                "X-GitHub-Event": "ping",
                "Content-Type": "application/json",
                "X-Hub-Signature-256": f"sha256={sig}",
            },
        )

    assert resp.status_code == 200
    assert resp.json().get("status") == "ok"
    mock_track.assert_called_once_with(
        user_id="user-uuid-1",
        repo_full_name="alice/my-app",
        repos_limit=3,
    )


def test_webhook_org_repo_resolves_owner_and_tracks():
    secret = "org_owner_secret"
    payload = {
        "action": "opened",
        "number": 5,
        "repository": {
            "full_name": "acme-org/backend",
            "owner": {"id": 9001, "login": "acme-org", "type": "Organization"},
        },
        "sender": {"id": 77, "login": "contributor"},
    }
    payload_bytes = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), payload_bytes, hashlib.sha256).hexdigest()

    with patch.dict(os.environ, {"N3MO_SAAS_MODE": "true", "GITHUB_PAT": "mock_pat"}), \
         patch("n3mo.api.webhook_handler.get_org_owner_user", return_value={"id": "owner-uuid", "webhook_secret": secret}), \
         patch("n3mo.api.webhook_handler.get_subscription", return_value={"status": "active", "repos_limit": 5}), \
         patch("n3mo.api.webhook_handler.check_and_track_repo", return_value=(True, "")) as mock_track, \
         patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.return_value.__enter__.return_value = MagicMock()
        resp = client.post(
            "/webhook",
            content=payload_bytes,
            headers={
                "X-GitHub-Event": "pull_request",
                "Content-Type": "application/json",
                "X-Hub-Signature-256": f"sha256={sig}",
            },
        )

    assert resp.status_code == 200
    assert resp.json().get("status") == "accepted"
    mock_track.assert_called_once_with(
        user_id="owner-uuid",
        repo_full_name="acme-org/backend",
        repos_limit=5,
    )
    mock_urlopen.assert_called_once()
