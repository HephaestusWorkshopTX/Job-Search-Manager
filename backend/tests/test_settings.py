"""Tests for runtime Gmail credentials/disconnect and scheduler settings."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.services.gmail import tokens


class TestGmailControls:
    def test_save_and_reset_gmail_credentials(
        self, client: TestClient, monkeypatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.delenv("GMAIL_CLIENT_ID", raising=False)
        monkeypatch.delenv("GMAIL_CLIENT_SECRET", raising=False)
        monkeypatch.setattr("app.api.gmail.reschedule", lambda: None)

        assert client.get("/api/gmail/configured").json() == {"configured": False}

        # Setting client_id without a secret fails with 422.
        bad = client.put(
            "/api/gmail/credentials",
            json={"client_id": "cid-1", "client_secret": ""},
        )
        assert bad.status_code == 422

        saved = client.put(
            "/api/gmail/credentials",
            json={
                "client_id": "cid-1",
                "client_secret": "sec-1",
                "redirect_uri": "https://app.example/api/gmail/callback",
            },
        )
        assert saved.status_code == 200
        body = saved.json()
        assert body["source"] == "custom"
        assert body["client_id"] == "cid-1"
        assert body["secret_set"] is True
        assert "sec-1" not in str(body)
        assert client.get("/api/gmail/configured").json() == {"configured": True}

        # Updating redirect_uri without re-entering secret keeps existing secret.
        updated = client.put(
            "/api/gmail/credentials",
            json={"client_id": "cid-2", "client_secret": "", "redirect_uri": ""},
        )
        assert updated.status_code == 200
        assert updated.json()["client_id"] == "cid-2"
        assert tokens.client_secret() == "sec-1"

        # Clearing client_id reverts to env.
        cleared = client.put(
            "/api/gmail/credentials",
            json={"client_id": "", "client_secret": "", "redirect_uri": ""},
        )
        assert cleared.status_code == 200
        assert cleared.json()["source"] == "env"
        assert client.get("/api/gmail/configured").json() == {"configured": False}

    def test_disconnect_removes_token_and_oauth_state(
        self, client: TestClient, monkeypatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        tokens.save_token({"refresh_token": "tok", "email": "alex@example.com"})
        tokens.create_auth_state("https://app.example/api/gmail/callback")
        assert tokens.is_connected() is True

        resp = client.post("/api/gmail/disconnect")
        assert resp.status_code == 200
        assert resp.json() == {"connected": False}
        assert tokens.is_connected() is False
        assert not tokens.token_path().exists()

    def test_gmail_status_reports_star_write_capability(
        self, client: TestClient, monkeypatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        tokens.save_token({
            "refresh_token": "tok",
            "email": "alex@example.com",
            "scope": "https://www.googleapis.com/auth/gmail.readonly",
        })

        readonly = client.get("/api/gmail/status")
        assert readonly.status_code == 200
        assert readonly.json()["can_star"] is False

        token = tokens.load_token()
        token["scope"] = (
            "https://www.googleapis.com/auth/gmail.readonly "
            "https://www.googleapis.com/auth/gmail.modify"
        )
        tokens.save_token(token)

        writable = client.get("/api/gmail/status")
        assert writable.status_code == 200
        assert writable.json()["can_star"] is True

        token["scope"] = "https://www.googleapis.com/auth/gmail.messages.modify"
        tokens.save_token(token)

        granular_only = client.get("/api/gmail/status")
        assert granular_only.status_code == 200
        assert granular_only.json()["can_star"] is False

        token["scope"] = "https://www.googleapis.com/auth/gmail.modify.restricted"
        tokens.save_token(token)

        restricted_only = client.get("/api/gmail/status")
        assert restricted_only.status_code == 200
        assert restricted_only.json()["can_star"] is False



class TestSchedulerSettingsApi:
    def test_get_put_and_reset_scheduler_settings(
        self, client: TestClient, monkeypatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setattr("app.scheduler.reschedule", lambda: None)

        initial = client.get("/api/settings/scheduler")
        assert initial.status_code == 200
        assert initial.json()["source"] == "env"

        saved = client.put(
            "/api/settings/scheduler",
            json={
                "gmail_sync_enabled": False,
                "gmail_sync_interval_minutes": 30,
                "job_sources_enabled": True,
                "job_sources_interval_hours": 12,
            },
        )
        assert saved.status_code == 200
        data = saved.json()
        assert data["source"] == "custom"
        assert data["gmail_sync_enabled"] is False
        assert data["gmail_sync_interval_minutes"] == 30
        assert data["job_sources_interval_hours"] == 12.0

        reverted = client.delete("/api/settings/scheduler")
        assert reverted.status_code == 200
        assert reverted.json()["source"] == "env"
