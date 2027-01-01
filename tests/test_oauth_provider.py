from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from pydantic import AnyUrl

from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from oauth_provider import TelegramOAuthProvider


class TelegramOAuthProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_pkce_code_exchange_refresh_rotation_and_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = TelegramOAuthProvider(
                "https://gateway.example",
                str(Path(tmp) / "oauth.sqlite3"),
                Fernet.generate_key().decode("ascii"),
            )
            client = OAuthClientInformationFull(
                client_id="grok-test-client",
                redirect_uris=[AnyUrl("https://client.example/callback")],
                token_endpoint_auth_method="none",
                scope="telegram",
            )
            await provider.register_client(client)

            params = AuthorizationParams(
                state="client-state-value",
                scopes=["telegram"],
                code_challenge="test-pkce-challenge",
                redirect_uri=AnyUrl("https://client.example/callback"),
                redirect_uri_provided_explicitly=True,
                resource="https://gateway.example/mcp",
            )
            login_url = await provider.authorize(client, params)
            oauth_state = parse_qs(urlparse(login_url).query)["oauth_state"][0]
            self.assertTrue(await provider.state_is_valid(oauth_state))
            context = await provider.state_context(oauth_state)
            self.assertEqual(context["client_id"], client.client_id)

            callback = await provider.complete_telegram_login(oauth_state, "telegram-user-42")
            callback_params = parse_qs(urlparse(callback).query)
            self.assertEqual(callback_params["state"], ["client-state-value"])
            code = callback_params["code"][0]

            auth_code = await provider.load_authorization_code(client, code)
            self.assertIsNotNone(auth_code)
            with provider._connect() as db:
                code_payloads = [row["payload"] for row in db.execute("SELECT payload FROM oauth_codes")]
            self.assertNotIn(code, str(code_payloads))
            tokens = await provider.exchange_authorization_code(client, auth_code)
            with provider._connect() as db:
                access_payloads = [row["payload"] for row in db.execute("SELECT payload FROM oauth_access_tokens")]
                refresh_payloads = [row["payload"] for row in db.execute("SELECT payload FROM oauth_refresh_tokens")]
            self.assertNotIn(tokens.access_token, str(access_payloads))
            self.assertNotIn(tokens.refresh_token, str(refresh_payloads))
            access = await provider.load_access_token(tokens.access_token)
            self.assertEqual(access.telegram_user_id, "telegram-user-42")
            self.assertEqual(access.resource, "https://gateway.example/mcp")
            self.assertIsNone(await provider.load_authorization_code(client, code))

            refresh = await provider.load_refresh_token(client, tokens.refresh_token)
            rotated = await provider.exchange_refresh_token(client, refresh, ["telegram"])
            self.assertIsNone(await provider.load_access_token(tokens.access_token))
            rotated_access = await provider.load_access_token(rotated.access_token)
            self.assertEqual(rotated_access.telegram_user_id, "telegram-user-42")
            self.assertEqual(rotated_access.resource, "https://gateway.example/mcp")

            await provider.revoke_token(rotated_access)
            self.assertIsNone(await provider.load_access_token(rotated.access_token))
            self.assertIsNone(await provider.load_refresh_token(client, rotated.refresh_token))

    async def test_state_is_single_use_and_expires_from_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            provider = TelegramOAuthProvider(
                "https://gateway.example",
                str(Path(tmp) / "oauth.sqlite3"),
                Fernet.generate_key().decode("ascii"),
            )
            client = OAuthClientInformationFull(
                client_id="test-client",
                redirect_uris=[AnyUrl("https://client.example/callback")],
                token_endpoint_auth_method="none",
                scope="telegram",
            )
            await provider.register_client(client)
            params = AuthorizationParams(
                state=None,
                scopes=["telegram"],
                code_challenge="pkce",
                redirect_uri=AnyUrl("https://client.example/callback"),
                redirect_uri_provided_explicitly=True,
                resource="https://gateway.example/mcp",
            )
            login_url = await provider.authorize(client, params)
            state = parse_qs(urlparse(login_url).query)["oauth_state"][0]
            await provider.complete_telegram_login(state, "telegram-user-99")
            self.assertFalse(await provider.state_is_valid(state))


if __name__ == "__main__":
    unittest.main()
