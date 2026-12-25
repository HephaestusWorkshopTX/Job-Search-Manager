"""Gmail OAuth token lifecycle.

Tokens persist to a JSON file under the data dir (gitignored, bind-mounted in
Docker). Single-user app — file storage beats a DB table here. The file holds
the refresh token, access token cache, account email, and any pending OAuth
state; it is plaintext, acceptable on a self-hosted single-user box.
"""

import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx

GMAIL_MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
# users.messages.modify currently requires gmail.modify (or broader) in the
# REST API. Request only that scope because it includes the read access sync
# already needs; requesting readonly separately would trigger granular consent
# without reducing the effective permission set.
SCOPES = [GMAIL_MODIFY_SCOPE]
# Accepted user-OAuth scopes for REST users.messages.modify. That endpoint's
# reference also lists gmail.modify.restricted, but only for service accounts
# with domain-wide delegation — not this user OAuth flow. The newer
# gmail.messages* granular scopes shown by Gmail's MCP surface are not accepted
# by this REST endpoint, so neither class marks the connection star-capable.
_STAR_WRITE_SCOPES = {
    "https://mail.google.com/",
    GMAIL_MODIFY_SCOPE,
}
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"

_EXPIRY_SKEW_SECONDS = 60


class OAuthError(RuntimeError):
    pass


def _data_dir() -> Path:
    env_dir = os.environ.get("DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    candidates = (
        Path("/data"),
        Path(__file__).resolve().parents[4] / "data",
        Path.cwd() / "data",
    )
    # Prefer a directory that already holds a token or credentials file so
    # creating a sibling data dir (e.g. for scheduler.json) never shadows it.
    for candidate in candidates:
        if (candidate / "gmail_token.json").exists() or (
            candidate / "gmail_token.creds.json"
        ).exists():
            return candidate
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return Path.cwd() / "data"


def token_path() -> Path:
    override = os.environ.get("GMAIL_TOKEN_FILE", "").strip()
    return Path(override) if override else _data_dir() / "gmail_token.json"


def _state_path() -> Path:
    return token_path().with_suffix(".oauth.json")


def _creds_path() -> Path:
    return token_path().with_suffix(".creds.json")


def load_credentials() -> dict | None:
    path = _creds_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def save_credentials(
    new_client_id: str,
    new_client_secret: str = "",
    new_redirect_uri: str = "",
) -> dict:
    old_cid = client_id()
    cid = new_client_id.strip()
    csec = new_client_secret.strip()
    ruri = new_redirect_uri.strip()
    path = _creds_path()
    if not cid:
        path.unlink(missing_ok=True)
        if old_cid and old_cid != client_id():
            disconnect()
        return credentials_summary()
    existing = load_credentials() or {}
    secret_to_store = csec or str(existing.get("client_secret") or "")
    if not secret_to_store:
        raise ValueError("client_secret is required when setting a new client_id")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "client_id": cid,
                "client_secret": secret_to_store,
                "redirect_uri": ruri,
            },
            indent=2,
        )
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass
    if old_cid and old_cid != cid:
        disconnect()
    return credentials_summary()


def credentials_summary() -> dict:
    custom = load_credentials()
    if custom and custom.get("client_id"):
        return {
            "source": "custom",
            "client_id": str(custom.get("client_id") or ""),
            "secret_set": bool(custom.get("client_secret")),
            "redirect_uri": str(custom.get("redirect_uri") or ""),
        }
    return {
        "source": "env",
        "client_id": os.environ.get("GMAIL_CLIENT_ID", ""),
        "secret_set": bool(os.environ.get("GMAIL_CLIENT_SECRET", "")),
        "redirect_uri": os.environ.get("GMAIL_REDIRECT_URI", ""),
    }


def client_id() -> str:
    custom = load_credentials()
    if custom and custom.get("client_id"):
        return str(custom["client_id"])
    return os.environ.get("GMAIL_CLIENT_ID", "")


def client_secret() -> str:
    custom = load_credentials()
    if custom and custom.get("client_secret"):
        return str(custom["client_secret"])
    return os.environ.get("GMAIL_CLIENT_SECRET", "")


def is_configured() -> bool:
    return bool(client_id() and client_secret())


def redirect_uri(base_url: str) -> str:
    custom = load_credentials()
    if custom and custom.get("redirect_uri"):
        return str(custom["redirect_uri"])
    explicit = os.environ.get("GMAIL_REDIRECT_URI")
    if explicit:
        return explicit
    public = os.environ.get("PUBLIC_URL", "").rstrip("/")
    base = public or base_url.rstrip("/")
    return f"{base}/api/gmail/callback"


def disconnect() -> bool:
    removed = False
    for path in (token_path(), _state_path()):
        if path.exists():
            path.unlink(missing_ok=True)
            removed = True
    return removed


def load_token() -> dict | None:
    path = token_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def save_token(data: dict) -> None:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def is_connected() -> bool:
    token = load_token()
    return bool(token and token.get("refresh_token"))


def granted_scopes() -> set[str]:
    token = load_token()
    if not token:
        return set()
    return set(str(token.get("scope") or "").split())


def has_star_write_scope() -> bool:
    """True when the stored grant can add Gmail's STARRED label."""
    return bool(granted_scopes() & _STAR_WRITE_SCOPES)


def create_auth_state(redirect: str) -> str:
    state = secrets.token_urlsafe(24)
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": state, "redirect_uri": redirect}))
    return state


def consume_auth_state(state: str) -> str | None:
    """Return the redirect_uri if `state` matches the pending one, else None."""
    path = _state_path()
    if not path.exists():
        return None
    try:
        pending = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    path.unlink(missing_ok=True)
    if pending.get("state") != state:
        return None
    return pending.get("redirect_uri")


def build_auth_url(redirect: str, state: str) -> str:
    params = {
        "client_id": client_id(),
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def exchange_code(code: str, redirect: str) -> dict:
    response = httpx.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id(),
            "client_secret": client_secret(),
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if response.status_code != 200:
        raise OAuthError(f"token exchange failed: {response.status_code} {response.text[:200]}")
    return response.json()


def _fetch_account_email(access_token: str) -> str | None:
    try:
        response = httpx.get(
            PROFILE_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=30
        )
        if response.status_code == 200:
            return response.json().get("emailAddress")
    except httpx.HTTPError:
        pass
    return None


def complete_authorization(code: str, redirect: str) -> dict:
    """Exchange code, enrich with account email, persist, return stored token."""
    token = exchange_code(code, redirect)
    token["obtained_at"] = time.time()
    email = _fetch_account_email(token.get("access_token", ""))
    if email:
        token["email"] = email
    save_token(token)
    return token


def get_access_token() -> str:
    token = load_token()
    if token is None:
        raise OAuthError("Gmail is not connected")
    if token.get("access_token") and time.time() < token.get("expires_at", 0) - _EXPIRY_SKEW_SECONDS:
        return token["access_token"]
    if not token.get("refresh_token"):
        raise OAuthError("Gmail token has no refresh_token — reconnect required")
    response = httpx.post(
        TOKEN_URL,
        data={
            "refresh_token": token["refresh_token"],
            "client_id": client_id(),
            "client_secret": client_secret(),
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if response.status_code != 200:
        raise OAuthError(f"token refresh failed: {response.status_code}")
    fresh = response.json()
    token["access_token"] = fresh["access_token"]
    token["expires_at"] = time.time() + fresh.get("expires_in", 3600)
    token["obtained_at"] = time.time()
    save_token(token)
    return token["access_token"]


def account_email() -> str | None:
    token = load_token()
    return token.get("email") if token else None
