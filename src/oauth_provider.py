from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken
from pydantic import AnyUrl

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken


class TelegramAccessToken(AccessToken):
    telegram_user_id: str | None = None


class TelegramRefreshToken(RefreshToken):
    resource: str | None = None
    telegram_user_id: str | None = None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class TelegramOAuthProvider(
    OAuthAuthorizationServerProvider[AuthorizationCode, TelegramRefreshToken, TelegramAccessToken]
):
    """SQLite-backed MCP OAuth provider. Raw bearer and refresh tokens are never persisted."""

    def __init__(self, public_base_url: str, database_path: str, encryption_key: str):
        self.public_base_url = public_base_url.rstrip("/")
        self.database_path = Path(database_path)
        try:
            self._fernet = Fernet(encryption_key.encode("ascii"))
        except Exception as exc:
            raise RuntimeError("SESSION_ENCRYPTION_KEY must be a valid Fernet key") from exc
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        os.umask(0o077)
        with self._connect() as db:
            db.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    encrypted_metadata BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state_hash TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_codes (
                    code_hash TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_access_tokens (
                    token_hash TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    family_id TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_refresh_tokens (
                    token_hash TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    family_id TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS oauth_access_family ON oauth_access_tokens(family_id);
                CREATE INDEX IF NOT EXISTS oauth_refresh_family ON oauth_refresh_tokens(family_id);
                """
            )
        try:
            os.chmod(self.database_path, 0o600)
        except OSError:
            pass

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10, isolation_level="IMMEDIATE")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _seal(self, value: str) -> bytes:
        return self._fernet.encrypt(value.encode("utf-8"))

    def _open(self, value: bytes) -> str:
        try:
            return self._fernet.decrypt(value).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise RuntimeError("OAuth client metadata cannot be decrypted") from exc

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT encrypted_metadata FROM oauth_clients WHERE client_id = ?",
                (client_id,),
            ).fetchone()
        if row is None:
            return None
        return OAuthClientInformationFull.model_validate_json(self._open(row["encrypted_metadata"]))

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.client_id or not client_info.redirect_uris:
            raise RegistrationError("invalid_client_metadata", "OAuth client ID and redirect URIs are required")
        if len(client_info.redirect_uris) > 10:
            raise RegistrationError("invalid_client_metadata", "At most 10 redirect URIs are allowed")
        for redirect_uri in client_info.redirect_uris:
            parsed = urlparse(str(redirect_uri))
            local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            if parsed.scheme != "https" and not local_http:
                raise RegistrationError("invalid_redirect_uri", "Redirect URIs must use HTTPS except loopback development URLs")
            if parsed.username or parsed.password or parsed.fragment:
                raise RegistrationError("invalid_redirect_uri", "Redirect URIs cannot contain credentials or fragments")
        if client_info.token_endpoint_auth_method not in {"none", "client_secret_post", "client_secret_basic"}:
            raise RegistrationError("invalid_client_metadata", "Unsupported token endpoint authentication method")
        raw = self._seal(client_info.model_dump_json())
        with self._connect() as db:
            db.execute(
                "INSERT INTO oauth_clients(client_id, encrypted_metadata) VALUES (?, ?) "
                "ON CONFLICT(client_id) DO UPDATE SET encrypted_metadata=excluded.encrypted_metadata",
                (client_info.client_id, raw),
            )

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        expected_resource = self.public_base_url + "/mcp"
        if str(params.resource or "").rstrip("/") != expected_resource.rstrip("/"):
            raise AuthorizeError("invalid_request", "The authorization request must target this MCP resource")
        if not client.client_id:
            raise ValueError("OAuth client ID is missing")
        state = secrets.token_urlsafe(32)
        payload = {
            "client_id": client.client_id,
            "client_name": client.client_name or "Registered MCP client",
            "client_state": params.state,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "code_challenge": params.code_challenge,
            "scopes": params.scopes or ["telegram"],
            "resource": params.resource,
        }
        with self._connect() as db:
            db.execute(
                "INSERT INTO oauth_states(state_hash, payload, expires_at) VALUES (?, ?, ?)",
                (_digest(state), json.dumps(payload), time.time() + 600),
            )
        return f"{self.public_base_url}/auth?{urlencode({'oauth_state': state})}"

    async def state_is_valid(self, state: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM oauth_states WHERE state_hash=? AND expires_at>?",
                (_digest(state), time.time()),
            ).fetchone()
        return row is not None

    async def state_context(self, state: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM oauth_states WHERE state_hash=? AND expires_at>?",
                (_digest(state), time.time()),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    async def complete_telegram_login(self, state: str, telegram_user_id: str) -> str:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM oauth_states WHERE state_hash=? AND expires_at>?",
                (_digest(state), time.time()),
            ).fetchone()
            if row is None:
                raise ValueError("OAuth authorization request expired or is invalid")
            payload = json.loads(row["payload"])
            code = secrets.token_urlsafe(48)
            code_data = AuthorizationCode(
                code=code,
                client_id=payload["client_id"],
                redirect_uri=AnyUrl(payload["redirect_uri"]),
                redirect_uri_provided_explicitly=bool(payload["redirect_uri_provided_explicitly"]),
                expires_at=time.time() + 120,
                scopes=payload["scopes"],
                code_challenge=payload["code_challenge"],
                resource=payload.get("resource"),
            )
            db.execute("DELETE FROM oauth_states WHERE state_hash=?", (_digest(state),))
            db.execute(
                "INSERT INTO oauth_codes(code_hash, payload, expires_at) VALUES (?, ?, ?)",
                (_digest(code), json.dumps({
                    "authorization_code": code_data.model_dump(mode="json", exclude={"code"}),
                    "telegram_user_id": str(telegram_user_id),
                }), code_data.expires_at),
            )
        return construct_redirect_uri(
            payload["redirect_uri"],
            code=code,
            state=payload.get("client_state"),
        )

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload, expires_at FROM oauth_codes WHERE code_hash=? AND expires_at>?",
                (_digest(authorization_code), time.time()),
            ).fetchone()
        if row is None:
            return None
        code_data = json.loads(row["payload"])["authorization_code"]
        code_data["code"] = authorization_code
        code = AuthorizationCode.model_validate(code_data)
        return code if code.client_id == client.client_id else None

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if not client.client_id or authorization_code.client_id != client.client_id:
            raise TokenError("invalid_grant", "Authorization code does not belong to this client")
        now = int(time.time())
        access = secrets.token_urlsafe(48)
        refresh = secrets.token_urlsafe(48)
        family = secrets.token_urlsafe(24)
        access_data = TelegramAccessToken(
            token=access,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            expires_at=now + 3600,
            resource=authorization_code.resource,
            telegram_user_id=None,
        )
        refresh_data = TelegramRefreshToken(
            token=refresh,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            expires_at=now + 60 * 60 * 24 * 30,
            resource=authorization_code.resource,
            telegram_user_id=None,
        )
        with self._connect() as db:
            row = db.execute(
                "SELECT payload, expires_at FROM oauth_codes WHERE code_hash=?",
                (_digest(authorization_code.code),),
            ).fetchone()
            if row is None or row["expires_at"] <= now:
                raise TokenError("invalid_grant", "Authorization code was already used or expired")
            stored_payload = json.loads(row["payload"])
            stored = stored_payload["authorization_code"]
            if stored["client_id"] != client.client_id:
                raise TokenError("invalid_grant", "Authorization code client mismatch")
            account_id = str(stored_payload.get("telegram_user_id") or "")
            if not account_id:
                raise TokenError("invalid_grant", "Telegram account binding is missing")
            access_data.telegram_user_id = account_id
            refresh_data.telegram_user_id = account_id
            db.execute("DELETE FROM oauth_codes WHERE code_hash=?", (_digest(authorization_code.code),))
            db.execute(
                "INSERT INTO oauth_access_tokens(token_hash,payload,family_id,expires_at) VALUES (?,?,?,?)",
                (_digest(access), access_data.model_dump_json(exclude={"token"}), family, now + 3600),
            )
            db.execute(
                "INSERT INTO oauth_refresh_tokens(token_hash,payload,family_id,expires_at) VALUES (?,?,?,?)",
                (_digest(refresh), refresh_data.model_dump_json(exclude={"token"}), family, now + 60 * 60 * 24 * 30),
            )
        return OAuthToken(
            access_token=access,
            refresh_token=refresh,
            token_type="Bearer",
            expires_in=3600,
            scope=" ".join(authorization_code.scopes),
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> TelegramRefreshToken | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload, expires_at FROM oauth_refresh_tokens WHERE token_hash=? AND expires_at>?",
                (_digest(refresh_token), time.time()),
            ).fetchone()
        if row is None:
            return None
        token_data = json.loads(row["payload"])
        token_data["token"] = refresh_token
        token = TelegramRefreshToken.model_validate(token_data)
        return token if token.client_id == client.client_id else None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: TelegramRefreshToken, scopes: list[str]
    ) -> OAuthToken:
        if not client.client_id or refresh_token.client_id != client.client_id:
            raise TokenError("invalid_grant", "Refresh token client mismatch")
        now = int(time.time())
        new_access = secrets.token_urlsafe(48)
        new_refresh = secrets.token_urlsafe(48)
        access_data = TelegramAccessToken(
            token=new_access,
            client_id=client.client_id,
            scopes=scopes,
            expires_at=now + 3600,
            resource=refresh_token.resource,
            telegram_user_id=refresh_token.telegram_user_id,
        )
        refresh_data = TelegramRefreshToken(
            token=new_refresh,
            client_id=client.client_id,
            scopes=scopes,
            expires_at=now + 60 * 60 * 24 * 30,
            resource=refresh_token.resource,
            telegram_user_id=refresh_token.telegram_user_id,
        )
        with self._connect() as db:
            row = db.execute(
                "SELECT family_id, expires_at FROM oauth_refresh_tokens WHERE token_hash=?",
                (_digest(refresh_token.token),),
            ).fetchone()
            if row is None or row["expires_at"] <= now:
                raise TokenError("invalid_grant", "Refresh token was already used or expired")
            family = row["family_id"]
            db.execute("DELETE FROM oauth_refresh_tokens WHERE token_hash=?", (_digest(refresh_token.token),))
            db.execute("DELETE FROM oauth_access_tokens WHERE family_id=?", (family,))
            db.execute(
                "INSERT INTO oauth_access_tokens(token_hash,payload,family_id,expires_at) VALUES (?,?,?,?)",
                (_digest(new_access), access_data.model_dump_json(exclude={"token"}), family, now + 3600),
            )
            db.execute(
                "INSERT INTO oauth_refresh_tokens(token_hash,payload,family_id,expires_at) VALUES (?,?,?,?)",
                (_digest(new_refresh), refresh_data.model_dump_json(exclude={"token"}), family, now + 60 * 60 * 24 * 30),
            )
        return OAuthToken(
            access_token=new_access,
            refresh_token=new_refresh,
            token_type="Bearer",
            expires_in=3600,
            scope=" ".join(scopes),
        )

    async def load_access_token(self, token: str) -> TelegramAccessToken | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload, expires_at FROM oauth_access_tokens WHERE token_hash=? AND expires_at>?",
                (_digest(token), time.time()),
            ).fetchone()
        if row is None:
            return None
        access_data = json.loads(row["payload"])
        access_data["token"] = token
        access = TelegramAccessToken.model_validate(access_data)
        expected_resource = self.public_base_url + "/mcp"
        if access.resource != expected_resource:
            return None
        return access

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        token_hash = _digest(token.token)
        with self._connect() as db:
            row = db.execute(
                "SELECT family_id FROM oauth_access_tokens WHERE token_hash=? "
                "UNION SELECT family_id FROM oauth_refresh_tokens WHERE token_hash=? LIMIT 1",
                (token_hash, token_hash),
            ).fetchone()
            if row:
                db.execute("DELETE FROM oauth_access_tokens WHERE family_id=?", (row["family_id"],))
                db.execute("DELETE FROM oauth_refresh_tokens WHERE family_id=?", (row["family_id"],))
