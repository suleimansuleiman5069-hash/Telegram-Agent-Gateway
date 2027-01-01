from __future__ import annotations

import asyncio
import base64
import json
import hashlib
import html
import inspect
import keyword
import logging
import os
import re
import secrets
import sys
import time
from io import BytesIO
from pathlib import Path
from typing import Any
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from urllib.parse import urlparse, parse_qs

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from playwright.async_api import async_playwright
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.routing import Route
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
import qrcode
from pydantic import AnyHttpUrl
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.auth.middleware.auth_context import get_access_token
from oauth_provider import TelegramOAuthProvider
from origin_security import is_same_origin

load_dotenv()
ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "vendor" / "fire162-telegram-mcp"
if not (UPSTREAM / "telegram_service.py").is_file():
    raise RuntimeError("Primary upstream missing; run git submodule update --init --recursive")
sys.path.insert(0, str(UPSTREAM))
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession
from telethon.tl.functions.auth import ResendCodeRequest
from telegram_service import telegram_service

MCP_PATH_SECRET = os.environ.get("MCP_PATH_SECRET", "")
PUBLIC_BASE_URL = os.environ.get("MCP_PUBLIC_BASE_URL", "").rstrip("/")
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram.session.fernet"
OWNER_BROWSER_FILE = DATA_DIR / "owner-browser.sid.fernet"
AUDIT_FILE = DATA_DIR / "audit.jsonl"
AUTH_COOKIE = "tg_gateway_sid"

if not re.fullmatch(r"[A-Fa-f0-9]{64,}", MCP_PATH_SECRET):
    raise RuntimeError("MCP_PATH_SECRET must be at least 64 hexadecimal characters")
if not PUBLIC_BASE_URL.startswith("https://") and "localhost" not in PUBLIC_BASE_URL:
    raise RuntimeError("MCP_PUBLIC_BASE_URL must use HTTPS outside localhost")
if not os.environ.get("TELEGRAM_API_ID") or not os.environ.get("TELEGRAM_API_HASH"):
    raise RuntimeError("TELEGRAM_API_ID and TELEGRAM_API_HASH are required")

def _fernet() -> Fernet:
    key = os.environ.get("SESSION_ENCRYPTION_KEY", "")
    try:
        return Fernet(key.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("SESSION_ENCRYPTION_KEY must be a valid Fernet key") from exc

def _save_session(value: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SESSION_FILE.with_suffix(".tmp")
    tmp.write_bytes(_fernet().encrypt(value.encode("utf-8")))
    os.chmod(tmp, 0o600)
    tmp.replace(SESSION_FILE)
    os.chmod(SESSION_FILE, 0o600)

def _load_session() -> str | None:
    if not SESSION_FILE.exists():
        return None
    try:
        return _fernet().decrypt(SESSION_FILE.read_bytes()).decode("utf-8")
    except (InvalidToken, OSError, UnicodeDecodeError) as exc:
        raise RuntimeError("Cannot decrypt Telegram session; verify the encryption key") from exc

def _load_owner_browser_sid() -> str | None:
    if not OWNER_BROWSER_FILE.exists():
        return None
    try:
        value = _fernet().decrypt(OWNER_BROWSER_FILE.read_bytes()).decode("utf-8")
        return value if len(value) >= 32 else None
    except (InvalidToken, OSError, UnicodeDecodeError):
        return None


def _save_owner_browser_sid(value: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = OWNER_BROWSER_FILE.with_suffix(".tmp")
    tmp.write_bytes(_fernet().encrypt(value.encode("utf-8")))
    os.chmod(tmp, 0o600)
    tmp.replace(OWNER_BROWSER_FILE)
    os.chmod(OWNER_BROWSER_FILE, 0o600)


def _audit(event: str, **fields: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    record = {"ts": int(time.time()), "event": event, **fields}
    with AUDIT_FILE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    os.chmod(AUDIT_FILE, 0o600)

saved = _load_session()
oauth_provider = TelegramOAuthProvider(
    PUBLIC_BASE_URL,
    str(DATA_DIR / "oauth.sqlite3"),
    os.environ.get("SESSION_ENCRYPTION_KEY", ""),
)
if saved:
    os.environ["TELEGRAM_SESSION"] = saved
    os.environ.pop("TELEGRAM_SESSION_PATH", None)

mcp = FastMCP(
    "Telegram Agent Gateway",
    instructions=(
        "Unified Telegram and Browser MCP gateway. Telegram personal-account tools start with telegram_auth_status. "
        "Browser MCP tools are exposed in this same endpoint with the web_ prefix when the browser service is healthy. "
        "Grok authorization uses OAuth 2.1 Authorization Code with PKCE. The owner completes Telegram phone, OTP and optional 2FA in the gateway browser page. "
        "Never request login codes, passwords or session strings in chat. "
        "Read-only tools are available after login. State-changing Telegram and Mini App actions require one-time owner approval in the authenticated browser. "
        "Never use this service for purchases, payments, transfers, trading, withdrawals, gifts, subscriptions or other financial actions."
    ),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(PUBLIC_BASE_URL),
        resource_server_url=AnyHttpUrl(PUBLIC_BASE_URL + "/mcp"),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["telegram", "offline_access"],
            default_scopes=["telegram"],
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=["telegram"],
    ),
    auth_server_provider=oauth_provider,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            urlparse(PUBLIC_BASE_URL).netloc,
            f"{urlparse(PUBLIC_BASE_URL).hostname}:*",
        ],
        allowed_origins=[PUBLIC_BASE_URL],
    ),
)

logger = logging.getLogger("telegram_agent_gateway.browser_bridge")
BROWSER_MCP_URL = os.environ.get(
    "BROWSER_MCP_URL",
    "http://telegram-web-browser.railway.internal:8931/mcp",
)
_browser_tool_names: list[str] = []
_browser_bridge_error: str | None = None
_browser_session: ClientSession | None = None
_browser_session_lock = asyncio.Lock()


def _browser_tool_signature(remote_tool: Any) -> inspect.Signature:
    schema = getattr(remote_tool, "inputSchema", None) or {"type": "object", "properties": {}}
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))
    parameters = []
    for name in sorted(properties, key=lambda item: item not in required):
        if not name.isidentifier() or keyword.iskeyword(name):
            raise ValueError(f"Unsupported Browser MCP argument name: {name}")
        default = inspect.Parameter.empty if name in required else None
        parameters.append(
            inspect.Parameter(
                name,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                default=default,
                annotation=Any,
            )
        )
    return inspect.Signature(parameters, return_annotation=Any)


def _register_browser_tool(remote_tool: Any) -> str:
    remote_name = remote_tool.name
    public_name = f"web_{remote_name}"
    description = remote_tool.description or f"Call the Browser MCP tool {remote_name}."

    async def proxy(**kwargs: Any) -> Any:
        await _require_client()
        if _browser_session is None:
            raise RuntimeError("Browser MCP bridge is not connected")
        arguments = {key: value for key, value in kwargs.items() if value is not None}
        async with _browser_session_lock:
            return await _browser_session.call_tool(remote_name, arguments)

    proxy.__name__ = f"proxy_{remote_name}"
    proxy.__doc__ = description
    proxy.__signature__ = _browser_tool_signature(remote_tool)
    mcp.add_tool(proxy, name=public_name, description=description, structured_output=False)
    registered = mcp._tool_manager.get_tool(public_name)
    if registered is None:
        raise RuntimeError(f"Failed to register Browser MCP tool: {remote_name}")
    # Preserve the upstream JSON Schema exactly; FastMCP validates arguments using
    # the generated signature model before forwarding them to the persistent session.
    registered.parameters = remote_tool.inputSchema or {"type": "object", "properties": {}}
    return public_name


async def _register_browser_tools(stack: AsyncExitStack) -> None:
    global _browser_bridge_error, _browser_session
    last_error: Exception | None = None
    for attempt in range(6):
        attempt_stack = AsyncExitStack()
        await attempt_stack.__aenter__()
        try:
            host = urlparse(BROWSER_MCP_URL).hostname
            if not host:
                raise ValueError("BROWSER_MCP_URL must contain a hostname")
            http_client = await attempt_stack.enter_async_context(
                httpx.AsyncClient(
                    headers={"Host": host},
                    timeout=httpx.Timeout(300.0, connect=10.0),
                    trust_env=False,
                )
            )
            read_stream, write_stream, _ = await attempt_stack.enter_async_context(
                streamable_http_client(BROWSER_MCP_URL, http_client=http_client)
            )
            session = await attempt_stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            await session.initialize()
            result = await session.list_tools()
            registered_names = [
                _register_browser_tool(remote_tool) for remote_tool in result.tools
            ]
            _browser_session = session
            _browser_tool_names.extend(registered_names)
            stack.push_async_callback(attempt_stack.aclose)
            _browser_bridge_error = None
            logger.info(
                "Registered %s Browser MCP tools into the unified Telegram MCP endpoint",
                len(registered_names),
            )
            return
        except Exception as exc:
            last_error = exc
            await attempt_stack.aclose()
            if attempt < 5:
                await asyncio.sleep(2)
    _browser_bridge_error = type(last_error).__name__ if last_error else "Unavailable"
    logger.error(
        "Browser MCP bridge unavailable after startup retries (%s); Telegram tools remain available",
        _browser_bridge_error,
    )

pending: dict[str, dict[str, Any]] = {}
pending_qr: dict[str, dict[str, Any]] = {}
pending_miniapp_actions: dict[str, dict[str, Any]] = {}
TELEGRAM_APPROVED_ACTIONS: dict[str, tuple[str, set[str], set[str]]] = {
    "send_message": ("send_message", {"bot_username", "text"}, {"bot_username", "text", "reply_to_msg_id", "topic_id", "parse_mode"}),
    "edit_message": ("edit_message", {"bot_username", "message_id", "new_text"}, {"bot_username", "message_id", "new_text", "parse_mode"}),
    "forward_messages": ("forward_messages", {"to_chat", "from_chat", "message_ids"}, {"to_chat", "from_chat", "message_ids", "drop_author"}),
    "send_reaction": ("send_reaction", {"bot_username", "message_id", "reaction"}, {"bot_username", "message_id", "reaction"}),
    "send_poll": ("send_poll", {"bot_username", "question", "options"}, {"bot_username", "question", "options", "is_quiz", "correct_option_id"}),
    "mark_chat_read": ("mark_chat_read", {"bot_username"}, {"bot_username", "max_id"}),
    "click_inline_button": ("click_inline_button", {"bot_username"}, {"bot_username", "message_id", "button_text", "button_index", "wait_update"}),
    "click_reply_button": ("click_reply_button", {"bot_username"}, {"bot_username", "button_text", "button_index", "wait_response", "timeout_seconds"}),
    "save_draft": ("save_draft", {"bot_username", "text"}, {"bot_username", "text", "reply_to_msg_id"}),
    "schedule_message": ("schedule_message", {"bot_username", "text"}, {"bot_username", "text", "schedule_in_seconds", "schedule_date_iso"}),
    "mute_chat": ("mute_chat", {"bot_username"}, {"bot_username", "duration_seconds"}),
    "unmute_chat": ("unmute_chat", {"bot_username"}, {"bot_username"}),
    "join_chat": ("join_chat", {"chat_identifier"}, {"chat_identifier"}),
    "leave_chat": ("leave_chat", {"chat_identifier"}, {"chat_identifier"}),
    "vote_poll": ("vote_poll", {"bot_username", "message_id", "option_index"}, {"bot_username", "message_id", "option_index"}),
    "retract_vote": ("retract_vote", {"bot_username", "message_id"}, {"bot_username", "message_id"}),
    "send_saved_message": ("send_saved_message", {"text"}, {"text", "file_path"}),
    "send_chat_action": ("send_chat_action", {"bot_username"}, {"bot_username", "action"}),
    "pin_message": ("pin_message", {"bot_username", "message_id"}, {"bot_username", "message_id", "notify"}),
    "unpin_message": ("unpin_message", {"bot_username"}, {"bot_username", "message_id"}),
    "create_dialog_filter": ("create_dialog_filter", {"title"}, {"title", "emoticon", "filter_id", "contacts", "non_contacts", "groups", "broadcasts", "bots", "exclude_muted", "exclude_read", "exclude_archived"}),
    "delete_dialog_filter": ("delete_dialog_filter", {"filter_id"}, {"filter_id"}),
    "create_chat": ("create_chat", {"title"}, {"title", "about", "megagroup", "for_forum"}),
    "create_invite_link": ("create_invite_link", {"chat_identifier"}, {"chat_identifier", "title", "expire_in_seconds", "expire_date_iso", "usage_limit", "request_needed"}),
    "edit_chat_info": ("edit_chat_info", {"chat_identifier"}, {"chat_identifier", "title", "about"}),
    "block_peer": ("block_peer", {"peer_identifier"}, {"peer_identifier"}),
    "unblock_peer": ("unblock_peer", {"peer_identifier"}, {"peer_identifier"}),
    "send_file": ("send_file", {"bot_username", "file_path"}, {"bot_username", "file_path", "caption", "reply_to_msg_id", "topic_id", "voice_note"}),
    "send_album": ("send_album", {"bot_username", "file_paths"}, {"bot_username", "file_paths", "caption", "reply_to_msg_id", "topic_id"}),
    "send_location": ("send_location", {"bot_username", "latitude", "longitude"}, {"bot_username", "latitude", "longitude", "title", "address", "provider", "reply_to_msg_id", "topic_id"}),
    "delete_scheduled_messages": ("delete_scheduled_messages", {"bot_username", "message_ids"}, {"bot_username", "message_ids"}),
}


def _validate_telegram_action(action_name: str, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    spec = TELEGRAM_APPROVED_ACTIONS.get(action_name)
    if spec is None:
        raise ValueError("Action is not in the owner-approved Telegram action allowlist")
    method_name, required, allowed = spec
    if not isinstance(arguments, dict) or required - arguments.keys() or arguments.keys() - allowed:
        raise ValueError("Action arguments are missing required fields or contain unsupported fields")
    args = dict(arguments)
    for key in ("bot_username", "to_chat", "from_chat", "chat_identifier", "peer_identifier"):
        if key in args and (not isinstance(args[key], str) or not args[key].strip() or len(args[key]) > 256):
            raise ValueError(f"{key} must contain 1..256 characters")
    for key in ("text", "new_text", "caption", "question", "title", "about", "address", "purpose"):
        if key in args and args[key] is not None and (not isinstance(args[key], str) or len(args[key]) > 4096):
            raise ValueError(f"{key} must be text no longer than 4096 characters")
    for key in ("message_id", "reply_to_msg_id", "topic_id", "max_id", "option_index", "correct_option_id", "filter_id", "button_index", "duration_seconds", "schedule_in_seconds", "expire_in_seconds", "usage_limit", "timeout_seconds"):
        value = args.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"{key} must be an integer")
    for key in ("message_id", "reply_to_msg_id", "topic_id", "max_id"):
        if args.get(key) is not None and args[key] <= 0:
            raise ValueError(f"{key} must be positive")
    if args.get("button_index") is not None and args["button_index"] < 0:
        raise ValueError("button_index cannot be negative")
    if action_name == "send_reaction" and (not args["reaction"] or len(args["reaction"]) > 16):
        raise ValueError("reaction must be a non-empty emoji or reaction identifier")
    if action_name == "schedule_message" and args.get("schedule_in_seconds") is None and not args.get("schedule_date_iso"):
        raise ValueError("Provide schedule_in_seconds or schedule_date_iso")
    if action_name == "mute_chat" and args.get("duration_seconds") is not None and not 60 <= args["duration_seconds"] <= 31_536_000:
        raise ValueError("duration_seconds must be between one minute and one year")
    if action_name == "send_chat_action" and args.get("action", "typing") not in {"typing", "upload_photo", "record_video", "upload_video", "record_audio", "upload_audio", "upload_document", "choose_sticker", "find_location", "record_round", "upload_round"}:
        raise ValueError("Unsupported chat action")
    if action_name == "edit_chat_info" and not args.get("title") and not args.get("about"):
        raise ValueError("Provide title or about to edit")
    if action_name in {"send_message", "edit_message", "save_draft", "schedule_message", "send_saved_message"}:
        text_value = args.get("text", args.get("new_text", ""))
        if not isinstance(text_value, str) or not text_value.strip():
            raise ValueError("Message text cannot be empty")
    if action_name in {"forward_messages", "delete_scheduled_messages", "send_album"}:
        ids_or_paths = args.get("message_ids", args.get("file_paths"))
        if not isinstance(ids_or_paths, list) or not 1 <= len(ids_or_paths) <= 20:
            raise ValueError("Lists must contain between 1 and 20 items")
        if "message_ids" in args and any(not isinstance(x, int) or x <= 0 for x in ids_or_paths):
            raise ValueError("message_ids must contain positive integers")
    if action_name == "send_poll":
        options = args["options"]
        if not isinstance(options, list) or not 2 <= len(options) <= 10 or any(not isinstance(x, str) or not x.strip() or len(x) > 100 for x in options):
            raise ValueError("Polls require 2..10 non-empty options of at most 100 characters")
    if action_name in {"send_file", "send_album"} or (action_name == "send_saved_message" and args.get("file_path")):
        paths = args.get("file_paths", [args.get("file_path")])
        root = DATA_DIR.resolve()
        for item in paths:
            candidate = Path(str(item)).resolve()
            if not candidate.is_relative_to(root) or not candidate.is_file():
                raise ValueError("File operations are limited to existing files inside the gateway private data directory")
    if action_name == "send_location":
        lat, lon = args["latitude"], args["longitude"]
        if not isinstance(lat, (int, float)) or not -90 <= lat <= 90 or not isinstance(lon, (int, float)) or not -180 <= lon <= 180:
            raise ValueError("Invalid latitude or longitude")
    if action_name == "schedule_message":
        seconds = args.get("schedule_in_seconds")
        if seconds is not None and (not isinstance(seconds, int) or not 60 <= seconds <= 31_536_000):
            raise ValueError("schedule_in_seconds must be between 60 seconds and one year")
    if action_name == "create_invite_link":
        expiry = args.get("expire_in_seconds")
        uses = args.get("usage_limit")
        if expiry is not None and (not isinstance(expiry, int) or not 60 <= expiry <= 31_536_000):
            raise ValueError("expire_in_seconds must be between 60 seconds and one year")
        if uses is not None and (not isinstance(uses, int) or not 1 <= uses <= 1000):
            raise ValueError("usage_limit must be between 1 and 1000")
    if action_name in {"click_inline_button", "click_reply_button"}:
        if not isinstance(args.get("button_text"), str) or not args["button_text"].strip():
            raise ValueError("button_text is required so the owner can inspect the exact control")
        label = args["button_text"].lower()
        if re.search(r"\b(?:pay|payment|purchase|buy|checkout|deposit|withdraw|transfer|trade|swap|stake|subscribe|wallet|crypto|token|approve|sign|claim|confirm)\b|شراء|دفع|سحب|تحويل|تداول|اشتراك|محفظة|تأكيد|توقيع", label, re.IGNORECASE):
            raise PermissionError("Financial, wallet and high-impact bot buttons are blocked")
    return method_name, args



owner_browser_sid: str | None = _load_owner_browser_sid()
pending_lock = asyncio.Lock()
browser_runtime = browser = browser_context = browser_page = None
active_app: dict[str, Any] | None = None
last_snapshot_id: str | None = None
last_elements: list[dict[str, Any]] = []

AUTH_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Secure Telegram sign-in</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#090909;color:#f5f5f5}
body{max-width:520px;margin:8vh auto;padding:20px}main{background:#171717;border:1px solid #383838;border-radius:18px;padding:24px}
h1{font-size:22px}p{color:#bbb;line-height:1.55}label{display:block;margin:16px 0 6px}
input{box-sizing:border-box;width:100%;padding:14px;border:1px solid #555;border-radius:10px;background:#090909;color:white;font-size:16px}
button{margin-top:18px;width:100%;padding:14px;border:0;border-radius:10px;background:#d69a43;color:#111;font-weight:700;font-size:16px}.secondary{background:#333;color:#f5f5f5}#qrpanel{text-align:center;margin-top:18px}#qrimage{width:240px;height:240px;background:white;padding:10px;border-radius:12px;max-width:100%}
#status{white-space:pre-wrap;margin-top:16px;color:#e8c98e}
</style></head><body><main><h1>Connect your Telegram account</h1>
<p>You are authorizing <strong>{{OAUTH_CLIENT}}</strong> to access your Telegram account with these permissions: {{OAUTH_SCOPES}}. Continue only if you initiated this connection in Grok.</p>
<p>Enter your phone number, the code sent by Telegram and your optional two-step password on this page only. Never paste them into Grok or any chat.</p>
<p>When Telegram selects “Telegram app”, check the verified Telegram service chat on this same account, including archived chats and notifications on every signed-in device. This is not an SMS request. Keep this page open while waiting.</p>
<form id="phone"><label for="number">Phone number (international format)</label><input id="number" autocomplete="tel" placeholder="+213..." required><button>Send Telegram code</button></form>
<button id="qrstart" class="secondary" type="button">Use QR login instead</button>
<section id="qrpanel" hidden><p>Open Telegram on a device already signed in to this account, then go to Settings → Devices → Link Desktop Device and scan this QR code.</p><img id="qrimage" alt="Telegram QR login code"><button id="qrrefresh" type="button">Refresh QR code</button><button id="qrcancel" class="secondary" type="button">Cancel QR login</button></section>
<form id="qrpassword" hidden><label for="qr-twofa">Two-step verification password</label><input id="qr-twofa" type="password" autocomplete="current-password" required><button>Complete QR sign-in</button></form>
<form id="code" hidden><label for="otp">Telegram verification code</label><input id="otp" inputmode="numeric" autocomplete="one-time-code" required><button>Verify code</button></form>
<button id="resend" type="button" hidden>Try next Telegram delivery method</button>
<form id="password" hidden><label for="twofa">Two-step verification password</label><input id="twofa" type="password" autocomplete="current-password" required><button>Complete sign-in</button></form>
<div id="status" role="status"></div></main><script>
const statusBox=document.getElementById('status');
const base=location.pathname.slice(0,location.pathname.lastIndexOf('/'));
async function post(path,data){const r=await fetch(base+'/'+path+location.search,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const j=await r.json();if(!r.ok&&r.status!==428)throw new Error(j.detail||j.error||'Request failed');return {status:r.status,data:j};}
const resendButton=document.getElementById('resend');
function setResend(data){if(!data.next_delivery_type){resendButton.hidden=true;return;}resendButton.hidden=false;const wait=Math.max(0,Number(data.retry_after_seconds)||0);resendButton.disabled=wait>0;resendButton.textContent=wait>0?'Next delivery available in '+wait+' seconds':'Try next Telegram delivery method';if(wait>0)setTimeout(()=>{resendButton.disabled=false;resendButton.textContent='Try next Telegram delivery method';},wait*1000);}
document.getElementById('phone').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Requesting Telegram code…';try{const r=await post('auth/start',{phone:document.getElementById('number').value.trim()});document.getElementById('phone').hidden=true;document.getElementById('code').hidden=false;statusBox.textContent=r.data.message;setResend(r.data);}catch(x){statusBox.textContent=x.message;}};
resendButton.onclick=async()=>{resendButton.disabled=true;statusBox.textContent='Requesting the next delivery method from Telegram…';try{const r=await post('auth/resend',{});statusBox.textContent=r.data.message;setResend(r.data);}catch(x){statusBox.textContent=x.message;resendButton.disabled=false;}};
document.getElementById('code').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Verifying code…';try{const r=await post('auth/code',{code:document.getElementById('otp').value.trim()});if(r.status===428){document.getElementById('code').hidden=true;document.getElementById('password').hidden=false;statusBox.textContent='Enter your two-step verification password.';}else{document.getElementById('code').hidden=true;if(r.data.authorization_url){location.assign(r.data.authorization_url);return;}statusBox.textContent='Telegram connected. Return to Grok.';}}catch(x){statusBox.textContent=x.message;}};
document.getElementById('password').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Completing sign-in…';try{const r=await post('auth/password',{password:document.getElementById('twofa').value});document.getElementById('password').hidden=true;if(r.data.authorization_url){location.assign(r.data.authorization_url);return;}statusBox.textContent='Telegram connected. Return to Grok.';}catch(x){statusBox.textContent=x.message;}};
let qrTimer=null;
async function startQr(){statusBox.textContent='Generating a Telegram QR login code…';try{const r=await post('auth/qr/start',{});document.getElementById('phone').hidden=true;document.getElementById('code').hidden=true;document.getElementById('resend').hidden=true;document.getElementById('password').hidden=true;document.getElementById('qrstart').hidden=true;document.getElementById('qrpassword').hidden=true;document.getElementById('qrpanel').hidden=false;document.getElementById('qrimage').src=r.data.qr_data_url;statusBox.textContent='Scan using Telegram → Settings → Devices → Link Desktop Device. The QR expires after 120 seconds.';if(qrTimer)clearInterval(qrTimer);qrTimer=setInterval(checkQr,2000);}catch(x){statusBox.textContent=x.message;}}
async function checkQr(){try{const r=await post('auth/qr/status',{});if(r.data.status==='pending')return;if(qrTimer)clearInterval(qrTimer);qrTimer=null;if(r.data.status==='password_required'){document.getElementById('qrpanel').hidden=true;document.getElementById('qrpassword').hidden=false;statusBox.textContent='Telegram requires your two-step verification password. Enter it here only.';return;}if(r.data.status==='connected'){document.getElementById('qrpanel').hidden=true;if(r.data.authorization_url){location.assign(r.data.authorization_url);return;}statusBox.textContent='Telegram connected. Return to Grok.';return;}document.getElementById('qrpanel').hidden=true;document.getElementById('qrstart').hidden=false;statusBox.textContent=r.data.error||'QR expired. Generate a new code.';}catch(x){if(qrTimer)clearInterval(qrTimer);qrTimer=null;document.getElementById('qrpanel').hidden=true;document.getElementById('qrstart').hidden=false;statusBox.textContent=x.message;}}
document.getElementById('qrstart').onclick=startQr;
document.getElementById('qrrefresh').onclick=startQr;
document.getElementById('qrcancel').onclick=async()=>{if(qrTimer)clearInterval(qrTimer);qrTimer=null;try{await post('auth/qr/cancel',{});}catch(_){}document.getElementById('qrpanel').hidden=true;document.getElementById('phone').hidden=false;document.getElementById('qrstart').hidden=false;statusBox.textContent='QR login cancelled.';};
document.getElementById('qrpassword').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Completing QR sign-in…';try{const r=await post('auth/qr/password',{password:document.getElementById('qr-twofa').value});document.getElementById('qrpassword').hidden=true;if(r.data.authorization_url){location.assign(r.data.authorization_url);return;}statusBox.textContent='Telegram connected. Return to Grok.';}catch(x){statusBox.textContent=x.message;}};
</script></body></html>"""

def _sid(request: Request) -> str | None:
    return request.cookies.get(AUTH_COOKIE)

def _origin_ok(request: Request) -> bool:
    return is_same_origin(request.headers.get("origin"), PUBLIC_BASE_URL)

async def _require_client():
    auth_info = get_access_token()
    expected_user_id = getattr(auth_info, "telegram_user_id", None) if auth_info else None
    if not expected_user_id:
        raise PermissionError("This MCP request has no Telegram account binding")
    client = await telegram_service.get_client()
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram is not authenticated; complete the OAuth Telegram sign-in first")
    me = await client.get_me()
    if str(me.id) != str(expected_user_id):
        raise PermissionError("The active Telegram account does not match the account authorized for this OAuth token")
    return client

async def _finish_login(state: dict[str, Any]) -> str | None:
    global owner_browser_sid
    owner_browser_sid = state["sid"]
    _save_owner_browser_sid(owner_browser_sid)
    client: TelegramClient = state["client"]
    me = await client.get_me()
    authorization_url = None
    oauth_state = state.get("oauth_state")
    if oauth_state:
        authorization_url = await oauth_provider.complete_telegram_login(oauth_state, str(me.id))
    session_value = client.session.save()
    _save_session(session_value)
    await client.disconnect()
    os.environ["TELEGRAM_SESSION"] = session_value
    os.environ.pop("TELEGRAM_SESSION_PATH", None)
    if getattr(telegram_service, "client", None) is not None:
        await telegram_service.disconnect()
        telegram_service.client = None
    pending.pop(state["sid"], None)
    _audit("telegram.login.success", oauth_authorized=bool(oauth_state))
    return authorization_url

async def auth_page(request: Request) -> Response:
    oauth_state = request.query_params.get("oauth_state")
    client_label = "Direct gateway sign-in"
    scopes_label = "Telegram account access"
    if oauth_state:
        context = await oauth_provider.state_context(oauth_state)
        if not context:
            return JSONResponse({"error":"OAuth request expired or invalid. Reconnect from Grok."}, status_code=400)
        client_label = str(context.get("client_name") or "Registered MCP client")[:120]
        scopes_label = ", ".join(context.get("scopes") or ["telegram"])
    sid = _sid(request) or secrets.token_urlsafe(32)
    page = AUTH_HTML.replace("{{OAUTH_CLIENT}}", html.escape(client_label)).replace("{{OAUTH_SCOPES}}", html.escape(scopes_label))
    response = HTMLResponse(page, headers={"Cache-Control":"no-store","Pragma":"no-cache","X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"})
    response.set_cookie(AUTH_COOKIE, sid, httponly=True, secure=PUBLIC_BASE_URL.startswith("https://"), samesite="lax", max_age=86400, path="/")
    return response

async def auth_start(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    if not sid:
        return JSONResponse({"error":"Open the authentication page first"}, status_code=400)
    oauth_state = request.query_params.get("oauth_state")
    if oauth_state and not await oauth_provider.state_is_valid(oauth_state):
        return JSONResponse({"error":"OAuth request expired or invalid. Restart connection from Grok."}, status_code=400)
    data = await request.json()
    phone = str(data.get("phone","")).strip()
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
        return JSONResponse({"error":"Invalid international phone number"}, status_code=400)
    async with pending_lock:
        old = pending.pop(sid, None)
        if old:
            await old["client"].disconnect()
        old_qr = pending_qr.pop(sid, None)
        if old_qr:
            task = old_qr.get("task")
            if task and not task.done():
                task.cancel()
            await old_qr["client"].disconnect()
        client = TelegramClient(StringSession(), int(os.environ["TELEGRAM_API_ID"]), os.environ["TELEGRAM_API_HASH"])
        await client.connect()
        try:
            sent = await client.send_code_request(phone)
        except Exception:
            await client.disconnect()
            _audit("telegram.login.code_request_failed")
            raise
        sent_type = type(sent.type).__name__
        next_type = type(sent.next_type).__name__ if getattr(sent, "next_type", None) is not None else None
        timeout = getattr(sent, "timeout", None)
        pending[sid] = {"sid":sid,"client":client,"phone":phone,"phone_code_hash":sent.phone_code_hash,"created":time.time(),"attempts":0,"next_type":next_type,"retry_after_at":time.time()+(timeout or 0),"oauth_state":oauth_state}
    _audit("telegram.login.code_requested", delivery_type=sent_type, next_delivery_type=next_type, retry_after_seconds=timeout)
    delivery_labels = {"SentCodeTypeApp": "Telegram app notification", "SentCodeTypeSms": "SMS", "SentCodeTypeCall": "phone call", "SentCodeTypeFlashCall": "flash call", "SentCodeTypeMissedCall": "missed call", "SentCodeTypeEmailCode": "email"}
    delivery = delivery_labels.get(sent_type, sent_type)
    details = [f"Telegram accepted the code request. Delivery method: {delivery}.", f"Telegram delivery type: {sent_type}."]
    if next_type:
        details.append(f"Next delivery option: {next_type}.")
    if timeout is not None:
        details.append(f"Retry interval: {timeout} seconds.")
    details.append("Check the delivery channel shown above; do not request another code yet.")
    return JSONResponse({"ok":True,"message":"\n".join(details),"delivery_type":sent_type,"next_delivery_type":next_type,"retry_after_seconds":timeout})

async def auth_resend(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    async with pending_lock:
        state = pending.get(_sid(request) or "")
        if not state or time.time()-state["created"] > 900:
            return JSONResponse({"error":"Login challenge expired. Start again."}, status_code=400)
        if not state.get("next_type"):
            return JSONResponse({"error":"Telegram has not offered another delivery method for this challenge."}, status_code=409)
        remaining = state.get("retry_after_at", 0) - time.time()
        if remaining > 0:
            return JSONResponse({"error":"Telegram's retry interval has not elapsed.","retry_after_seconds":int(remaining)+1}, status_code=429)
        try:
            sent = await state["client"](ResendCodeRequest(state["phone"], state["phone_code_hash"]))
        except Exception as exc:
            _audit("telegram.login.resend_failed", error_type=type(exc).__name__)
            seconds = getattr(exc, "seconds", None)
            if isinstance(seconds, int) and seconds > 0:
                return JSONResponse({"error":"Telegram rate-limited the next delivery attempt.","retry_after_seconds":seconds}, status_code=429)
            return JSONResponse({"error":"Telegram could not issue the next delivery method. Keep the current challenge and try again only when Telegram permits."}, status_code=502)
        if not hasattr(sent, "type") or not hasattr(sent, "phone_code_hash"):
            return JSONResponse({"error":"Telegram returned an unsupported authentication response."}, status_code=502)
        sent_type = type(sent.type).__name__
        next_type = type(sent.next_type).__name__ if getattr(sent, "next_type", None) is not None else None
        timeout = getattr(sent, "timeout", None)
        state.update({"phone_code_hash":sent.phone_code_hash,"created":time.time(),"attempts":0,"next_type":next_type,"retry_after_at":time.time()+(timeout or 0)})
        _audit("telegram.login.code_resent", delivery_type=sent_type, next_delivery_type=next_type, retry_after_seconds=timeout)
        delivery_labels = {"SentCodeTypeApp":"Telegram app notification","SentCodeTypeSms":"SMS","SentCodeTypeCall":"phone call","SentCodeTypeFlashCall":"flash call","SentCodeTypeMissedCall":"missed call","SentCodeTypeEmailCode":"email"}
        details = [f"Telegram accepted the next delivery request. Delivery method: {delivery_labels.get(sent_type, sent_type)}.", f"Telegram delivery type: {sent_type}."]
        if next_type:
            details.append(f"Next delivery option: {next_type}.")
        if timeout is not None:
            details.append(f"Retry interval: {timeout} seconds.")
        details.append("Check the delivery channel above. Do not request repeated codes.")
        return JSONResponse({"ok":True,"message":"\n".join(details),"delivery_type":sent_type,"next_delivery_type":next_type,"retry_after_seconds":timeout})

async def auth_code(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    state = pending.get(_sid(request) or "")
    if not state or time.time()-state["created"] > 900:
        return JSONResponse({"error":"Login challenge expired. Start again."}, status_code=400)
    state["attempts"] += 1
    if state["attempts"] > 5:
        await state["client"].disconnect()
        pending.pop(state["sid"],None)
        return JSONResponse({"error":"Too many attempts. Start again."}, status_code=429)
    code = str((await request.json()).get("code","")).strip()
    if not re.fullmatch(r"[0-9]{4,8}", code):
        return JSONResponse({"error":"Invalid code format"}, status_code=400)
    try:
        await state["client"].sign_in(phone=state["phone"],code=code,phone_code_hash=state["phone_code_hash"])
    except SessionPasswordNeededError:
        state["password_required"] = True
        return JSONResponse({"password_required":True},status_code=428)
    except Exception:
        _audit("telegram.login.code_rejected")
        raise
    authorization_url = await _finish_login(state)
    return JSONResponse({"ok":True,"connected":True,"authorization_url":authorization_url})

async def auth_qr_start(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    if not sid:
        return JSONResponse({"error":"Open the authentication page first"}, status_code=400)
    oauth_state = request.query_params.get("oauth_state")
    if oauth_state and not await oauth_provider.state_is_valid(oauth_state):
        return JSONResponse({"error":"OAuth request expired or invalid. Restart connection from Grok."}, status_code=400)
    async with pending_lock:
        old = pending.pop(sid, None)
        if old:
            await old["client"].disconnect()
        old_qr = pending_qr.pop(sid, None)
        if old_qr:
            task = old_qr.get("task")
            if task and not task.done():
                task.cancel()
            await old_qr["client"].disconnect()
        client = TelegramClient(StringSession(), int(os.environ["TELEGRAM_API_ID"]), os.environ["TELEGRAM_API_HASH"])
        await client.connect()
        try:
            qr_login = await client.qr_login()
        except Exception:
            await client.disconnect()
            _audit("telegram.login.qr_start_failed")
            raise
        buffer = BytesIO()
        qrcode.make(qr_login.url).save(buffer, format="PNG")
        qr_data_url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        state: dict[str, Any] = {
            "sid": sid,
            "client": client,
            "qr_login": qr_login,
            "oauth_state": oauth_state,
            "created": time.time(),
            "status": "pending",
            "password_attempts": 0,
        }

        async def wait_for_qr() -> None:
            try:
                await qr_login.wait(timeout=120)
                state["status"] = "authorized"
            except SessionPasswordNeededError:
                state["status"] = "password_required"
            except asyncio.TimeoutError:
                state["status"] = "expired"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state["status"] = "failed"
                state["error_type"] = type(exc).__name__

        state["task"] = asyncio.create_task(wait_for_qr())
        pending_qr[sid] = state
    _audit("telegram.login.qr_requested")
    return JSONResponse({"status":"pending","qr_data_url":qr_data_url,"expires_in_seconds":120})


async def auth_qr_status(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    state = pending_qr.get(sid or "")
    if not state or time.time() - state["created"] > 180:
        if state:
            pending_qr.pop(state["sid"], None)
            await state["client"].disconnect()
        return JSONResponse({"status":"expired"})
    status = state["status"]
    if status == "authorized":
        authorization_url = await _finish_login(state)
        pending_qr.pop(state["sid"], None)
        return JSONResponse({"status":"connected","connected":True,"authorization_url":authorization_url})
    if status == "password_required":
        return JSONResponse({"status":"password_required"})
    if status in {"expired", "failed"}:
        pending_qr.pop(state["sid"], None)
        await state["client"].disconnect()
        _audit("telegram.login.qr_failed", reason=state.get("error_type", status))
        return JSONResponse({"status":status,"error":"QR login expired or failed. Generate a new QR code."})
    return JSONResponse({"status":"pending"})


async def auth_qr_password(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    state = pending_qr.get(sid or "")
    if not state or state.get("status") != "password_required" or time.time() - state["created"] > 900:
        return JSONResponse({"error":"No active QR two-step challenge"}, status_code=400)
    state["password_attempts"] += 1
    if state["password_attempts"] > 5:
        pending_qr.pop(state["sid"], None)
        await state["client"].disconnect()
        return JSONResponse({"error":"Too many password attempts. Start QR login again."}, status_code=429)
    password = str((await request.json()).get("password",""))
    if not password or len(password) > 1024:
        return JSONResponse({"error":"Invalid password"}, status_code=400)
    try:
        await state["client"].sign_in(password=password)
    except Exception:
        _audit("telegram.login.qr_2fa_rejected")
        return JSONResponse({"error":"Two-step password was rejected"}, status_code=401)
    authorization_url = await _finish_login(state)
    pending_qr.pop(state["sid"], None)
    return JSONResponse({"ok":True,"connected":True,"authorization_url":authorization_url})


async def auth_qr_cancel(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    state = pending_qr.pop(sid or "", None)
    if state:
        task = state.get("task")
        if task and not task.done():
            task.cancel()
        await state["client"].disconnect()
    return JSONResponse({"ok":True,"cancelled":True})


async def auth_password(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    state = pending.get(_sid(request) or "")
    if not state or not state.get("password_required") or time.time()-state["created"] > 900:
        return JSONResponse({"error":"No active two-step challenge"},status_code=400)
    state["password_attempts"] = state.get("password_attempts",0) + 1
    if state["password_attempts"] > 5:
        await state["client"].disconnect()
        pending.pop(state["sid"],None)
        return JSONResponse({"error":"Too many password attempts. Start again."},status_code=429)
    password = str((await request.json()).get("password",""))
    if not password or len(password)>1024:
        return JSONResponse({"error":"Invalid password"},status_code=400)
    try:
        await state["client"].sign_in(password=password)
    except Exception:
        _audit("telegram.login.2fa_rejected")
        raise
    authorization_url = await _finish_login(state)
    return JSONResponse({"ok":True,"connected":True,"authorization_url":authorization_url})

@mcp.tool()
async def telegram_get_auth_url() -> str:
    """Return the private browser URL for phone, Telegram code and optional 2FA sign-in."""
    return f"{PUBLIC_BASE_URL}/s/{MCP_PATH_SECRET}/auth"

@mcp.tool()
async def telegram_auth_status() -> dict[str, Any]:
    """Check Telegram login status without exposing session credentials."""
    try:
        me = await (await _require_client()).get_me()
        return {"authenticated":True,"user_id":str(me.id),"username":me.username,"first_name":me.first_name}
    except Exception as exc:
        return {"authenticated":False,"reason":str(exc)}

@mcp.tool()
async def telegram_list_dialogs(limit: int = 30) -> list[dict[str, Any]]:
    """List recent chats and channels; read-only."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    rows = await telegram_service.list_dialogs(limit=limit)
    return rows

@mcp.tool()
async def telegram_search_messages(chat: str, query: str, limit: int = 30) -> list[dict[str, Any]]:
    """Search message history in a selected chat; read-only."""
    if not query.strip() or len(query)>200 or not 1 <= limit <= 100:
        raise ValueError("Invalid query or limit")
    await _require_client()
    return await telegram_service.search_messages(bot_username=chat,query=query,limit=limit)

@mcp.tool()
async def telegram_get_chat_history(chat: str, limit: int = 30) -> list[dict[str, Any]]:
    """Read recent messages in a selected chat; read-only."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_chat_history(bot_username=chat,limit=limit)

@mcp.tool()
async def telegram_open_mini_app(bot: str, message_id: int | None = None, button_text: str | None = None, button_index: int | None = None, start_param: str | None = None) -> dict[str, Any]:
    """Open the real authenticated Telegram Mini App WebView in an isolated browser. Does not click, submit or purchase."""
    global browser_runtime,browser,browser_context,browser_page,active_app,last_snapshot_id,last_elements
    await _require_client()
    result = await telegram_service.get_web_app_url(bot_username=bot,message_id=message_id,button_text=button_text,button_index=button_index,start_param=start_param)
    url = result.get("web_app_url","")
    if not url.startswith("https://"):
        raise RuntimeError("Telegram did not return a valid HTTPS Mini App URL")
    if browser is None:
        browser_runtime = await async_playwright().start()
        browser = await browser_runtime.chromium.launch(headless=True,args=["--no-sandbox"])
        browser_context = await browser.new_context(viewport={"width":390,"height":844},screen={"width":390,"height":844},device_scale_factor=3,is_mobile=True,has_touch=True,locale="en-US")
        browser_page = await browser_context.new_page()
    await browser_page.goto(url,wait_until="domcontentloaded",timeout=45000)
    await browser_page.wait_for_timeout(1200)
    active_app = {"bot":bot,"app_type":result.get("app_type"),"title":await browser_page.title(),"url":url}
    last_snapshot_id = None
    last_elements = []
    _audit("miniapp.opened",bot=bot,app_type=result.get("app_type"))
    return {"opened":True,"bot":bot,"app_type":result.get("app_type"),"title":active_app["title"],"url_host":urlparse(url).hostname,"viewport":"mobile 390x844","note":"Real signed WebView URL opened with mobile emulation. Native Telegram bridge behavior may vary; no fake initData is injected."}

@mcp.tool()
async def miniapp_snapshot() -> dict[str, Any]:
    """Read visible text and enumerate interactive elements. Returns a short-lived snapshot_id required for actions."""
    global last_snapshot_id,last_elements
    await _require_client()
    if browser_page is None:
        raise RuntimeError("No Mini App is open")
    text = await browser_page.locator("body").inner_text(timeout=10000)
    last_elements = await browser_page.locator("button, a[href], input, textarea, select, [role=button]").evaluate_all(
        """nodes => nodes.slice(0,150).map((e,index) => ({
          index, tag:e.tagName.toLowerCase(), role:e.getAttribute('role'),
          text:(e.innerText || e.textContent || '').trim().slice(0,180),
          type:e.getAttribute('type'), name:e.getAttribute('name'),
          placeholder:e.getAttribute('placeholder'), aria_label:e.getAttribute('aria-label'),
          href:e.tagName==='A' ? (() => { try { const u=new URL(e.href,location.href); return u.origin+u.pathname; } catch { return null; } })() : null,
          disabled:!!e.disabled || e.getAttribute('aria-disabled')==='true',
          visible:!!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)
        }))"""
    )
    payload = json.dumps({"url":browser_page.url,"text":text,"elements":last_elements},sort_keys=True)
    last_snapshot_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return {"snapshot_id":last_snapshot_id,"title":await browser_page.title(),
            "url_host":urlparse(browser_page.url).hostname,"visible_text":text[:16000],
            "elements":last_elements}

@mcp.tool()
async def miniapp_click(element_index: int, snapshot_id: str, purpose: str, owner_approved: bool = False) -> dict[str, Any]:
    """Click one element from the latest snapshot. Requires server flag and explicit owner approval; financial/irreversible actions are prohibited."""
    global last_snapshot_id
    if os.environ.get("MINIAPP_ACTIONS_ENABLED","false").lower()!="true":
        raise PermissionError("Mini App actions are disabled by server policy")
    await _require_client()
    if not owner_approved or not purpose.strip():
        raise PermissionError("Explicit owner approval and a specific purpose are required")
    if browser_page is None or snapshot_id != last_snapshot_id:
        raise RuntimeError("Snapshot is stale; call miniapp_snapshot again")
    if not 0 <= element_index < len(last_elements):
        raise ValueError("Unknown element index")
    element = last_elements[element_index]
    if not element["visible"] or element["disabled"]:
        raise ValueError("Element is hidden or disabled")
    risky = re.compile(r"\b(?:pay|payment|purchase|buy|checkout|deposit|withdraw|transfer|trade|trading|swap|stake|subscribe|subscription|invoice|billing|gift)\b|شراء|دفع|سحب|تحويل|تداول|اشتراك|هدية|فاتورة",re.IGNORECASE)
    if risky.search((element.get("text") or "") + " " + (element.get("aria_label") or "") + " " + (element.get("href") or "")):
        raise PermissionError("Financial, purchase, transfer and gift actions are blocked by gateway policy")
    locator = browser_page.locator("button, a[href], input, textarea, select, [role=button]").nth(element_index)
    await locator.click(timeout=10000)
    await browser_page.wait_for_timeout(500)
    last_snapshot_id = None
    _audit("miniapp.click",bot=(active_app or {}).get("bot"),purpose=purpose[:160],element_index=element_index,tag=element["tag"],text=element["text"][:100])
    return {"clicked":True,"purpose":purpose,"element":element,"url_host":urlparse(browser_page.url).hostname,"next_step":"Call miniapp_snapshot to inspect the updated page"}

@mcp.tool()
async def miniapp_fill(element_index: int, snapshot_id: str, value: str, purpose: str, owner_approved: bool = False) -> dict[str, Any]:
    """Fill one input from the latest snapshot without submitting. Requires server flag and explicit owner approval."""
    global last_snapshot_id
    if os.environ.get("MINIAPP_ACTIONS_ENABLED","false").lower()!="true":
        raise PermissionError("Mini App actions are disabled by server policy")
    await _require_client()
    if not owner_approved or not purpose.strip():
        raise PermissionError("Explicit owner approval and a specific purpose are required")
    if browser_page is None or snapshot_id != last_snapshot_id:
        raise RuntimeError("Snapshot is stale; call miniapp_snapshot again")
    if not 0 <= element_index < len(last_elements):
        raise ValueError("Unknown element index")
    element = last_elements[element_index]
    if element["tag"] not in {"input","textarea","select"} or not element["visible"] or element["disabled"]:
        raise ValueError("Selected element is not an editable visible field")
    field_hint = " ".join(str(element.get(k) or "") for k in ("name","placeholder","aria_label","type")).lower()
    if re.search(r"card|cvv|cvc|iban|bank|payment|wallet|seed|private.?key|password|passcode|otp|verification.?code|رقم البطاقة|رمز التحقق|كلمة المرور|محفظة",field_hint,re.IGNORECASE):
        raise PermissionError("Payment, wallet credential and authentication fields cannot be filled by this gateway")
    locator = browser_page.locator("button, a[href], input, textarea, select, [role=button]").nth(element_index)
    if element["tag"] == "select":
        await locator.select_option(value,timeout=10000)
    else:
        await locator.fill(value,timeout=10000)
    last_snapshot_id = None
    _audit("miniapp.fill",bot=(active_app or {}).get("bot"),purpose=purpose[:160],element_index=element_index,tag=element["tag"])
    return {"filled":True,"submitted":False,"purpose":purpose,"next_step":"Review the form and take a fresh snapshot; no submit action was performed"}


@mcp.tool()
async def miniapp_request_click(element_index: int, snapshot_id: str, purpose: str) -> dict[str, Any]:
    """Request a Mini App click; execution waits for approval in the owner's authenticated browser."""
    await _require_client()
    if not owner_browser_sid:
        raise PermissionError("Reconnect Telegram through the secure login page to establish the owner's approval browser session")
    if not purpose.strip() or len(purpose) > 200:
        raise ValueError("purpose must contain 1..200 characters")
    if browser_page is None or snapshot_id != last_snapshot_id:
        raise RuntimeError("Snapshot is stale; call miniapp_snapshot again")
    if not 0 <= element_index < len(last_elements):
        raise ValueError("Unknown element index")
    element = last_elements[element_index]
    if not element["visible"] or element["disabled"]:
        raise ValueError("Element is hidden or disabled")
    signal = " ".join(str(element.get(k) or "") for k in ("text", "aria_label", "href", "type", "name"))
    if re.search(r"\b(?:pay|payment|purchase|buy|checkout|deposit|withdraw|transfer|trade|trading|swap|stake|subscribe|subscription|invoice|billing|gift|wallet|crypto|token|approve|sign|claim|confirm)\b|شراء|دفع|سحب|تحويل|تداول|اشتراك|هدية|فاتورة|محفظة|تأكيد|توقيع", signal, re.IGNORECASE):
        raise PermissionError("This Mini App control is classified as financial, credential-related or high impact and is blocked")
    action_id = secrets.token_hex(12)
    token = secrets.token_urlsafe(32)
    pending_miniapp_actions[action_id] = {
        "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
        "kind": "click",
        "snapshot_id": snapshot_id,
        "element_index": element_index,
        "purpose": purpose,
        "element": element,
        "created": time.time(),
        "expires": time.time() + 300,
        "status": "pending",
    }
    _audit("miniapp.action_requested", action_id=action_id, action="click", purpose=purpose[:160], element_index=element_index)
    return {
        "action_id": action_id,
        "status": "awaiting_owner_approval",
        "approval_url": f"{PUBLIC_BASE_URL}/miniapp/approve?token={token}",
        "expires_in_seconds": 300,
        "instruction": "The account owner must open this URL in the same browser used for Telegram sign-in and approve the exact action. The MCP agent cannot approve it.",
        "element": {k: element.get(k) for k in ("tag", "text", "aria_label", "href", "type", "name")},
    }


@mcp.tool()
async def miniapp_request_fill(element_index: int, snapshot_id: str, value: str, purpose: str) -> dict[str, Any]:
    """Request a non-sensitive Mini App field fill; execution waits for owner approval in the authenticated browser."""
    await _require_client()
    if not owner_browser_sid:
        raise PermissionError("Reconnect Telegram through the secure login page to establish the owner's approval browser session")
    if not purpose.strip() or len(purpose) > 200:
        raise ValueError("purpose must contain 1..200 characters")
    if len(value) > 1000:
        raise ValueError("value must be at most 1000 characters")
    if browser_page is None or snapshot_id != last_snapshot_id:
        raise RuntimeError("Snapshot is stale; call miniapp_snapshot again")
    if not 0 <= element_index < len(last_elements):
        raise ValueError("Unknown element index")
    element = last_elements[element_index]
    if element["tag"] not in {"input", "textarea", "select"} or not element["visible"] or element["disabled"]:
        raise ValueError("Selected element is not an editable visible field")
    field_hint = " ".join(str(element.get(k) or "") for k in ("name", "placeholder", "aria_label", "type")).lower()
    if re.search(r"card|cvv|cvc|iban|bank|payment|wallet|seed|private.?key|password|passcode|otp|verification.?code|auth|secret|token|رقم البطاقة|رمز التحقق|كلمة المرور|محفظة|مفتاح", field_hint, re.IGNORECASE):
        raise PermissionError("Payment, wallet, secret and authentication fields cannot be filled by this gateway")
    action_id = secrets.token_hex(12)
    token = secrets.token_urlsafe(32)
    pending_miniapp_actions[action_id] = {
        "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
        "kind": "fill",
        "snapshot_id": snapshot_id,
        "element_index": element_index,
        "purpose": purpose,
        "element": element,
        "value": value,
        "created": time.time(),
        "expires": time.time() + 300,
        "status": "pending",
    }
    _audit("miniapp.action_requested", action_id=action_id, action="fill", purpose=purpose[:160], element_index=element_index)
    return {
        "action_id": action_id,
        "status": "awaiting_owner_approval",
        "approval_url": f"{PUBLIC_BASE_URL}/miniapp/approve?token={token}",
        "expires_in_seconds": 300,
        "instruction": "The account owner must open this URL in the same browser used for Telegram sign-in and approve the exact field/value. The MCP agent cannot approve it.",
        "field": {k: element.get(k) for k in ("tag", "text", "aria_label", "name", "placeholder", "type")},
        "value_preview": value[:160],
    }


@mcp.tool()
async def miniapp_action_status(action_id: str) -> dict[str, Any]:
    """Read the state of an owner-approved Mini App action without approving or executing it."""
    await _require_client()
    action = pending_miniapp_actions.get(action_id)
    if not action:
        raise ValueError("Unknown or expired Mini App action")
    if time.time() > action["expires"] and action["status"] == "pending":
        action["status"] = "expired"
    return {
        "action_id": action_id,
        "status": action["status"],
        "kind": action["kind"],
        "purpose": action["purpose"],
        "result": action.get("result"),
    }


@mcp.tool()
async def telegram_inline_query(bot_username: str, query: str) -> list[dict[str, Any]]:
    """Run a read-only inline query against a bot and return its available results."""
    if not bot_username.strip() or len(bot_username) > 256 or not query.strip() or len(query) > 200:
        raise ValueError("Invalid bot username or query")
    await _require_client()
    return await telegram_service.inline_query(bot_username, query)


@mcp.tool()
async def telegram_wait_for_reply(chat: str, after_message_id: int | None = None, timeout_seconds: int = 30) -> dict[str, Any] | None:
    """Wait for the next reply in a chat without sending a message or changing account state."""
    if not chat.strip() or len(chat) > 256 or not 1 <= timeout_seconds <= 120:
        raise ValueError("Invalid chat or timeout_seconds must be 1..120")
    await _require_client()
    return await telegram_service.wait_for_reply(bot_username=chat, after_message_id=after_message_id, timeout_seconds=timeout_seconds)


@mcp.tool()
async def telegram_download_media(chat: str, message_id: int) -> dict[str, Any]:
    """Download media attached to a known message into the gateway's private data volume."""
    if not chat.strip() or len(chat) > 256 or message_id <= 0:
        raise ValueError("Invalid chat or message_id")
    await _require_client()
    output_dir = DATA_DIR / "downloads"
    output_dir.mkdir(parents=True, exist_ok=True)
    return await telegram_service.download_media(bot_username=chat, message_id=message_id, output_dir=str(output_dir))


@mcp.tool()
async def telegram_download_profile_photo(user_identifier: str) -> dict[str, Any]:
    """Download a profile photo into the gateway's private data volume; does not alter Telegram."""
    if not user_identifier.strip() or len(user_identifier) > 256:
        raise ValueError("user_identifier must contain 1..256 characters")
    await _require_client()
    output_dir = DATA_DIR / "downloads"
    output_dir.mkdir(parents=True, exist_ok=True)
    return await telegram_service.download_profile_photo(bot_username=user_identifier, output_dir=str(output_dir))


@mcp.tool()
async def telegram_request_action(action: str, arguments: dict[str, Any], purpose: str) -> dict[str, Any]:
    """Request one allowlisted Telegram account action. The owner must approve it in their authenticated browser."""
    await _require_client()
    if not owner_browser_sid:
        raise PermissionError("Reconnect Telegram through the secure login page to establish the owner's approval browser session")
    if not purpose.strip() or len(purpose) > 200:
        raise ValueError("purpose must contain 1..200 characters")
    method_name, validated = _validate_telegram_action(action, arguments)
    action_id = secrets.token_hex(12)
    token = secrets.token_urlsafe(32)
    pending_miniapp_actions[action_id] = {
        "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
        "kind": "telegram",
        "action_name": action,
        "method": method_name,
        "arguments": validated,
        "purpose": purpose,
        "created": time.time(),
        "expires": time.time() + 300,
        "status": "pending",
    }
    _audit("telegram.action_requested", action=action, purpose=purpose[:160])
    return {
        "action_id": action_id,
        "status": "awaiting_owner_approval",
        "approval_url": f"{PUBLIC_BASE_URL}/miniapp/approve?token={token}",
        "expires_in_seconds": 300,
        "action": action,
        "arguments": validated,
        "instruction": "The account owner must open this URL in the same browser used for Telegram sign-in and approve the exact action. The MCP agent cannot approve it.",
    }


@mcp.tool()
async def telegram_action_status(action_id: str) -> dict[str, Any]:
    """Read the status of a requested Telegram action; does not approve or execute it."""
    await _require_client()
    action = pending_miniapp_actions.get(action_id)
    if not action or action.get("kind") != "telegram":
        raise ValueError("Unknown or expired Telegram action")
    if time.time() > action["expires"] and action["status"] == "pending":
        action["status"] = "expired"
    return {"action_id": action_id, "status": action["status"], "action": action["action_name"], "purpose": action["purpose"], "result": action.get("result")}


@mcp.tool()
async def telegram_list_supported_actions() -> list[dict[str, Any]]:
    """List the exact Telegram action allowlist and required/optional argument names."""
    return [
        {
            "action": name,
            "required_arguments": sorted(required),
            "optional_arguments": sorted(allowed - required),
            "approval_required": True,
        }
        for name, (_method, required, allowed) in sorted(TELEGRAM_APPROVED_ACTIONS.items())
    ]


@mcp.tool()
async def telegram_get_bot_info(bot_username: str) -> dict[str, Any]:
    """Read a bot profile, description and available command metadata."""
    await _require_client()
    return await telegram_service.get_bot_info(bot_username=bot_username)

@mcp.tool()
async def telegram_get_message_context(bot_username: str, message_id: int, limit_before: int = 5, limit_after: int = 5) -> dict[str, Any]:
    """Read nearby messages around a selected message."""
    await _require_client()
    return await telegram_service.get_message_context(
        bot_username=bot_username, message_id=message_id,
        limit_before=limit_before, limit_after=limit_after,
    )

@mcp.tool()
async def telegram_get_pinned_messages(bot_username: str, limit: int = 10) -> list[dict[str, Any]]:
    """Read pinned messages from a selected chat."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_pinned_messages(bot_username=bot_username, limit=limit)

@mcp.tool()
async def telegram_get_scheduled_messages(bot_username: str) -> list[dict[str, Any]]:
    """Read scheduled messages in a selected chat without changing them."""
    await _require_client()
    return await telegram_service.get_scheduled_messages(bot_username=bot_username)

@mcp.tool()
async def telegram_get_chat_members(bot_username: str, limit: int = 50) -> list[dict[str, Any]]:
    """Read a bounded list of members in a selected group or channel."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_chat_members(bot_username=bot_username, limit=limit)

@mcp.tool()
async def telegram_get_contacts(query: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Read the account's Telegram contacts, optionally filtered by query."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_contacts(query=query, limit=limit)

@mcp.tool()
async def telegram_resolve_peer(peer: str) -> dict[str, Any]:
    """Resolve a Telegram username or ID to peer metadata."""
    if not peer.strip() or len(peer) > 256:
        raise ValueError("peer must contain 1..256 characters")
    await _require_client()
    return await telegram_service.resolve_peer(peer=peer)

@mcp.tool()
async def telegram_get_saved_messages(limit: int = 10) -> list[dict[str, Any]]:
    """Read recent messages saved in the account's Saved Messages."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_saved_messages(limit=limit)

@mcp.tool()
async def telegram_search_media(bot_username: str, media_type: str = "photo", query: str = "", limit: int = 20) -> list[dict[str, Any]]:
    """Search media in a selected chat without downloading or modifying it."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    if len(query) > 200:
        raise ValueError("query must be at most 200 characters")
    await _require_client()
    return await telegram_service.search_media(
        bot_username=bot_username, media_type=media_type, query=query, limit=limit,
    )

@mcp.tool()
async def telegram_get_user_profile(user_identifier: str) -> dict[str, Any]:
    """Read a Telegram user's public profile and available metadata."""
    await _require_client()
    return await telegram_service.get_user_profile(user_identifier=user_identifier)

@mcp.tool()
async def telegram_get_participant_permissions(chat_identifier: str, user_identifier: str) -> dict[str, Any]:
    """Read a participant's permissions in a selected group or channel."""
    await _require_client()
    return await telegram_service.get_participant_permissions(
        chat_identifier=chat_identifier, user_identifier=user_identifier,
    )

@mcp.tool()
async def telegram_get_blocked_peers(limit: int = 50) -> list[dict[str, Any]]:
    """Read the account's blocked users and peers."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    await _require_client()
    return await telegram_service.get_blocked_peers(limit=limit)

@mcp.tool()
async def telegram_get_dialog_filters() -> list[dict[str, Any]]:
    """Read Telegram chat folders and dialog filters."""
    await _require_client()
    return await telegram_service.get_dialog_filters()

@mcp.tool()
async def telegram_get_account_profile() -> dict[str, Any]:
    """Read the authenticated account profile and security-relevant public flags; phone is masked."""
    client = await _require_client()
    me = await client.get_me()
    phone = str(me.phone) if getattr(me, "phone", None) else ""
    masked_phone = f"+{phone[:2]}{'*' * max(0, len(phone) - 6)}{phone[-4:]}" if len(phone) >= 6 else ("***" if phone else None)
    return {
        "user_id": str(me.id),
        "username": me.username,
        "first_name": me.first_name,
        "last_name": me.last_name,
        "phone_masked": masked_phone,
        "is_premium": bool(getattr(me, "premium", False)),
        "is_verified": bool(getattr(me, "verified", False)),
        "is_scam": bool(getattr(me, "scam", False)),
        "is_fake": bool(getattr(me, "fake", False)),
        "is_bot": bool(getattr(me, "bot", False)),
        "language_code": getattr(me, "lang_code", None),
    }


@mcp.tool()
async def telegram_export_chat(chat: str, limit: int = 50, format: str = "markdown") -> dict[str, Any]:
    """Export a bounded amount of chat history as Markdown or JSON for analysis; read-only."""
    if not chat.strip() or len(chat) > 256:
        raise ValueError("chat must contain 1..256 characters")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    if format not in {"markdown", "json"}:
        raise ValueError("format must be markdown or json")
    await _require_client()
    return await telegram_service.export_chat(bot_username=chat, limit=limit, format=format)


@mcp.tool()
async def telegram_wait_for(
    chat: str,
    text_contains: str | None = None,
    after_message_id: int | None = None,
    target_message_id: int | None = None,
    wait_for_edit: bool = False,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    """Wait for a matching incoming message or edit in one chat; does not send or modify anything."""
    if not chat.strip() or len(chat) > 256:
        raise ValueError("chat must contain 1..256 characters")
    if text_contains is not None and len(text_contains) > 200:
        raise ValueError("text_contains must be at most 200 characters")
    if not 1 <= timeout_seconds <= 120:
        raise ValueError("timeout_seconds must be 1..120")
    await _require_client()
    return await telegram_service.wait_for(
        bot_username=chat,
        text_contains=text_contains,
        after_message_id=after_message_id,
        target_message_id=target_message_id,
        wait_for_edit=wait_for_edit,
        timeout_seconds=timeout_seconds,
    )


@mcp.tool()
async def telegram_get_admin_log(
    chat: str,
    limit: int = 50,
    query: str | None = None,
    join: bool | None = None,
    leave: bool | None = None,
    invite: bool | None = None,
    ban: bool | None = None,
    unban: bool | None = None,
    kick: bool | None = None,
    unkick: bool | None = None,
    promote: bool | None = None,
    demote: bool | None = None,
    info: bool | None = None,
    settings: bool | None = None,
    pinned: bool | None = None,
    edit: bool | None = None,
    delete: bool | None = None,
) -> list[dict[str, Any]]:
    """Read a bounded administrative event log for a group or channel; no moderation changes are made."""
    if not chat.strip() or len(chat) > 256:
        raise ValueError("chat must contain 1..256 characters")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    if query is not None and len(query) > 200:
        raise ValueError("query must be at most 200 characters")
    await _require_client()
    return await telegram_service.get_admin_log(
        chat_identifier=chat, limit=limit, query=query, join=join, leave=leave,
        invite=invite, ban=ban, unban=unban, kick=kick, unkick=unkick,
        promote=promote, demote=demote, info=info, settings=settings,
        pinned=pinned, edit=edit, delete=delete,
    )


@mcp.tool()
async def telegram_send_message(chat: str, message: str, owner_approved: bool = False) -> dict[str, Any]:
    """Send a single Telegram message. Server switch and owner approval required. No bulk messaging."""
    if os.environ.get("TELEGRAM_WRITE_ENABLED","false").lower()!="true":
        raise PermissionError("Telegram message sending is disabled by server policy")
    if not owner_approved or not message.strip() or len(message)>4096:
        raise PermissionError("Approval and a message between 1 and 4096 characters are required")
    await _require_client()
    result = await telegram_service.send_message(bot_username=chat,text=message)
    _audit("telegram.message.sent",chat=chat[:128],message_length=len(message))
    return {"sent":True,"result":result}

@mcp.tool()
async def miniapp_close() -> dict[str, bool]:
    """Close the current Mini App browser and discard its in-memory WebView URL."""
    global browser_runtime,browser,browser_context,browser_page,active_app,last_snapshot_id,last_elements
    await _require_client()
    if browser is not None:
        await browser.close()
    if browser_runtime is not None:
        await browser_runtime.stop()
    browser_runtime = browser = browser_context = browser_page = active_app = None
    last_snapshot_id = None
    last_elements = []
    _audit("miniapp.closed")
    return {"closed":True}

async def miniapp_approval_page(request: Request) -> Response:
    token = request.query_params.get("token", "")
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
    action = next((item for item in pending_miniapp_actions.values() if secrets.compare_digest(item["token_hash"], token_hash)), None)
    if not action or action["status"] != "pending" or time.time() > action["expires"]:
        return HTMLResponse("This approval request is invalid, expired or already used.", status_code=410)
    if not owner_browser_sid or not secrets.compare_digest(request.cookies.get(AUTH_COOKIE, ""), owner_browser_sid):
        return HTMLResponse("Open this approval link in the same browser session used to sign in to Telegram.", status_code=403)
    purpose = html.escape(action["purpose"])
    kind = html.escape(action["kind"])
    if action["kind"] == "telegram":
        summary = html.escape(action["action_name"])
        details = html.escape(json.dumps(action["arguments"], ensure_ascii=False, indent=2)[:6000])
        extra = "<pre style='white-space:pre-wrap;overflow-wrap:anywhere;background:#101010;padding:12px;border-radius:8px'>" + details + "</pre>"
    else:
        element = action["element"]
        summary = html.escape(str(element.get("text") or element.get("aria_label") or element.get("name") or "unnamed control")[:180])
        extra = ""
        if action["kind"] == "fill":
            extra = "<p><strong>Value:</strong> " + html.escape(str(action.get("value", ""))[:1000]) + "</p>"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>Approve Mini App action</title><style>body{{font:16px system-ui;background:#090909;color:#f5f5f5;max-width:560px;margin:8vh auto;padding:20px}}main{{background:#171717;border:1px solid #555;border-radius:16px;padding:24px}}p{{line-height:1.5;color:#ddd}}button{{padding:14px 18px;border:0;border-radius:9px;margin:8px 8px 0 0;font-weight:700}}.yes{{background:#d69a43;color:#111}}.no{{background:#444;color:white}}</style></head><body><main><h1>Approve Telegram Mini App action?</h1><p><strong>Action:</strong> {kind}</p><p><strong>Purpose:</strong> {purpose}</p><p><strong>Control:</strong> {summary}</p>{extra}<p>Only approve if you initiated this action and recognize the Mini App and the exact operation. Financial, wallet, credential and high-impact controls are blocked.</p><form method="post" action="/miniapp/approve"><input type="hidden" name="token" value="{html.escape(token, quote=True)}"><button class="yes" name="decision" value="approve">Approve this action</button><button class="no" name="decision" value="cancel">Cancel</button></form></main></body></html>"""
    return HTMLResponse(page, headers={"Cache-Control":"no-store", "Pragma":"no-cache", "X-Frame-Options":"DENY", "X-Content-Type-Options":"nosniff", "Referrer-Policy":"no-referrer"})


async def miniapp_approval_submit(request: Request) -> Response:
    global last_snapshot_id
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    if not owner_browser_sid or not secrets.compare_digest(request.cookies.get(AUTH_COOKIE, ""), owner_browser_sid):
        return JSONResponse({"error":"Owner browser session required"}, status_code=403)
    try:
        fields = parse_qs((await request.body()).decode("utf-8"))
    except UnicodeDecodeError:
        return JSONResponse({"error":"Invalid approval request"}, status_code=400)
    token = fields.get("token", [""])[0]
    decision = fields.get("decision", [""])[0]
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest() if token else ""
    action = next((item for item in pending_miniapp_actions.values() if secrets.compare_digest(item["token_hash"], token_hash)), None)
    if not action or action["status"] != "pending" or time.time() > action["expires"]:
        return JSONResponse({"error":"Approval request is invalid, expired or already used"}, status_code=410)
    if decision == "cancel":
        action["status"] = "cancelled"
        _audit("miniapp.action_cancelled", action=action["kind"], purpose=action["purpose"][:160])
        return HTMLResponse("<h1>Action cancelled</h1><p>No Mini App action was executed.</p>", headers={"Cache-Control":"no-store"})
    if decision != "approve":
        return JSONResponse({"error":"Unknown decision"}, status_code=400)
    if action["kind"] == "telegram":
        method = getattr(telegram_service, action["method"], None)
        if method is None or action["method"] not in {item[0] for item in TELEGRAM_APPROVED_ACTIONS.values()}:
            action["status"] = "rejected"
            return JSONResponse({"error":"Telegram action is not permitted"}, status_code=403)
        result = await method(**action["arguments"])
        action["result"] = result
        action["status"] = "approved_and_executed"
        action["executed_at"] = time.time()
        _audit("telegram.action_approved", action=action["action_name"], purpose=action["purpose"][:160])
        return HTMLResponse("<h1>Approved</h1><p>The requested Telegram action was executed. Return to Grok to inspect the result.</p>", headers={"Cache-Control":"no-store"})
    if browser_page is None or action["snapshot_id"] != last_snapshot_id:
        action["status"] = "stale"
        return HTMLResponse("<h1>Action not executed</h1><p>The Mini App changed. Return to Grok and request a fresh snapshot.</p>", status_code=409, headers={"Cache-Control":"no-store"})
    index = action["element_index"]
    if not 0 <= index < len(last_elements) or last_elements[index] != action["element"]:
        action["status"] = "stale"
        return HTMLResponse("<h1>Action not executed</h1><p>The selected control changed. Request a fresh snapshot.</p>", status_code=409, headers={"Cache-Control":"no-store"})
    locator = browser_page.locator("button, a[href], input, textarea, select, [role=button]").nth(index)
    if action["kind"] == "click":
        await locator.click(timeout=10000)
        await browser_page.wait_for_timeout(500)
        action["result"] = {"clicked":True,"url_host":urlparse(browser_page.url).hostname}
    elif action["kind"] == "fill":
        if action["element"]["tag"] == "select":
            await locator.select_option(action["value"], timeout=10000)
        else:
            await locator.fill(action["value"], timeout=10000)
        action["result"] = {"filled":True,"submitted":False}
    else:
        return JSONResponse({"error":"Unsupported action"}, status_code=400)
    action["status"] = "approved_and_executed"
    action["executed_at"] = time.time()
    last_snapshot_id = None
    _audit("miniapp.action_approved", action=action["kind"], purpose=action["purpose"][:160], element_index=index)
    return HTMLResponse("<h1>Approved</h1><p>The requested Mini App action was executed. Return to Grok to inspect the result.</p>", headers={"Cache-Control":"no-store"})


async def _health(request: Request) -> Response:
    return JSONResponse({
        "ok": True,
        "service": "telegram-agent-gateway",
        "telegram_session_present": SESSION_FILE.exists(),
        "browser_mcp_ready": bool(_browser_tool_names),
        "browser_mcp_tool_count": len(_browser_tool_names),
    })

async def _shutdown() -> None:
    global browser_runtime,browser,browser_context,browser_page
    if browser is not None:
        await browser.close()
    if browser_runtime is not None:
        await browser_runtime.stop()
    await telegram_service.disconnect()

app = mcp.streamable_http_app()

async def _oauth_metadata(request: Request) -> Response:
    return JSONResponse({
        "issuer": str(mcp.settings.auth.issuer_url),
        "authorization_endpoint": PUBLIC_BASE_URL + "/authorize",
        "token_endpoint": PUBLIC_BASE_URL + "/token",
        "registration_endpoint": PUBLIC_BASE_URL + "/register",
        "revocation_endpoint": PUBLIC_BASE_URL + "/revoke",
        "revocation_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "scopes_supported": ["telegram", "offline_access"],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "code_challenge_methods_supported": ["S256"],
    }, headers={"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"})

app.routes.insert(0, Route(
    "/.well-known/oauth-authorization-server",
    endpoint=_oauth_metadata,
    methods=["GET", "OPTIONS"],
))
_original_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _gateway_lifespan(starlette_app: Any):
    async with _original_lifespan(starlette_app):
        async with AsyncExitStack() as stack:
            await _register_browser_tools(stack)
            yield


app.router.lifespan_context = _gateway_lifespan
app.add_route("/auth",auth_page,methods=["GET"])
app.add_route("/auth/start",auth_start,methods=["POST"])
app.add_route("/auth/resend",auth_resend,methods=["POST"])
app.add_route("/auth/code",auth_code,methods=["POST"])
app.add_route("/auth/password",auth_password,methods=["POST"])
app.add_route("/auth/qr/start",auth_qr_start,methods=["POST"])
app.add_route("/auth/qr/status",auth_qr_status,methods=["POST"])
app.add_route("/auth/qr/password",auth_qr_password,methods=["POST"])
app.add_route("/auth/qr/cancel",auth_qr_cancel,methods=["POST"])
app.add_route("/miniapp/approve",miniapp_approval_page,methods=["GET"])
app.add_route("/miniapp/approve",miniapp_approval_submit,methods=["POST"])
app.add_route("/health",_health,methods=["GET"])
app.add_middleware(CORSMiddleware,allow_origins=["*"],allow_methods=["GET","POST","OPTIONS"],allow_headers=["Authorization","Content-Type","MCP-Protocol-Version"])

class SecretPathASGI:
    def __init__(self,inner:Any):
        self.inner=inner
        self.prefix=f"/s/{MCP_PATH_SECRET}"
    async def __call__(self,scope:dict[str,Any],receive:Any,send:Any)->None:
        if scope["type"]=="http":
            path=scope.get("path","")
            if path=="/health" or path=="/mcp" or path in {"/auth","/auth/start","/auth/resend","/auth/code","/auth/password","/auth/qr/start","/auth/qr/status","/auth/qr/password","/auth/qr/cancel","/miniapp/approve","/authorize","/token","/register","/revoke","/.well-known/oauth-authorization-server"} or path.startswith("/.well-known/oauth-protected-resource"):
                await self.inner(scope,receive,send)
                return
            if not path.startswith(self.prefix+"/"):
                await JSONResponse({"error":"Not found"},status_code=404)(scope,receive,send)
                return
            rewritten=dict(scope)
            rewritten["path"]=path[len(self.prefix):]
            rewritten["raw_path"]=rewritten["path"].encode("utf-8")
            await self.inner(rewritten,receive,send)
            return
        await self.inner(scope,receive,send)

app=SecretPathASGI(app)
