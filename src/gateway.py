from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from playwright.async_api import async_playwright
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

load_dotenv()
ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "vendor" / "fire162-telegram-mcp"
if not (UPSTREAM / "telegram_service.py").is_file():
    raise RuntimeError("Primary upstream missing; run git submodule update --init --recursive")
sys.path.insert(0, str(UPSTREAM))
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession
from telegram_service import telegram_service

MCP_PATH_SECRET = os.environ.get("MCP_PATH_SECRET", "")
PUBLIC_BASE_URL = os.environ.get("MCP_PUBLIC_BASE_URL", "").rstrip("/")
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SESSION_FILE = DATA_DIR / "telegram.session.fernet"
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

def _audit(event: str, **fields: Any) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    record = {"ts": int(time.time()), "event": event, **fields}
    with AUDIT_FILE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    os.chmod(AUDIT_FILE, 0o600)

saved = _load_session()
if saved:
    os.environ["TELEGRAM_SESSION"] = saved
    os.environ.pop("TELEGRAM_SESSION_PATH", None)

mcp = FastMCP(
    "Telegram Agent Gateway",
    instructions=(
        "Telegram personal-account tools. Start with telegram_auth_status. "
        "If unauthenticated, call telegram_get_auth_url and have the owner complete phone, OTP and optional 2FA in their own browser. "
        "Never request login codes, passwords or session strings in chat. "
        "Read-only tools are available after login. Message sends and Mini App state changes are disabled by default. "
        "Never use this service for purchases, payments, transfers, trading, withdrawals, gifts, subscriptions or other financial actions."
    ),
)

pending: dict[str, dict[str, Any]] = {}
pending_lock = asyncio.Lock()
browser_runtime = browser = browser_context = browser_page = None
active_app: dict[str, Any] | None = None

AUTH_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Secure Telegram sign-in</title><style>
:root{color-scheme:dark;font-family:system-ui;background:#090909;color:#f5f5f5}
body{max-width:520px;margin:8vh auto;padding:20px}main{background:#171717;border:1px solid #383838;border-radius:18px;padding:24px}
h1{font-size:22px}p{color:#bbb;line-height:1.55}label{display:block;margin:16px 0 6px}
input{box-sizing:border-box;width:100%;padding:14px;border:1px solid #555;border-radius:10px;background:#090909;color:white;font-size:16px}
button{margin-top:18px;width:100%;padding:14px;border:0;border-radius:10px;background:#d69a43;color:#111;font-weight:700;font-size:16px}
#status{white-space:pre-wrap;margin-top:16px;color:#e8c98e}
</style></head><body><main><h1>Connect your Telegram account</h1>
<p>Enter your phone number, the code sent by Telegram and your optional two-step password on this page only. Never paste them into Grok or any chat.</p>
<form id="phone"><label for="number">Phone number (international format)</label><input id="number" autocomplete="tel" placeholder="+213..." required><button>Send Telegram code</button></form>
<form id="code" hidden><label for="otp">Telegram verification code</label><input id="otp" inputmode="numeric" autocomplete="one-time-code" required><button>Verify code</button></form>
<form id="password" hidden><label for="twofa">Two-step verification password</label><input id="twofa" type="password" autocomplete="current-password" required><button>Complete sign-in</button></form>
<div id="status" role="status"></div></main><script>
const statusBox=document.getElementById('status');
const base=location.pathname.slice(0,location.pathname.lastIndexOf('/'));
async function post(path,data){const r=await fetch(base+'/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const j=await r.json();if(!r.ok&&r.status!==428)throw new Error(j.detail||j.error||'Request failed');return {status:r.status,data:j};}
document.getElementById('phone').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Requesting Telegram code…';try{const r=await post('auth/start',{phone:document.getElementById('number').value.trim()});document.getElementById('phone').hidden=true;document.getElementById('code').hidden=false;statusBox.textContent=r.data.message;}catch(x){statusBox.textContent=x.message;}};
document.getElementById('code').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Verifying code…';try{const r=await post('auth/code',{code:document.getElementById('otp').value.trim()});if(r.status===428){document.getElementById('code').hidden=true;document.getElementById('password').hidden=false;statusBox.textContent='Enter your two-step verification password.';}else{document.getElementById('code').hidden=true;statusBox.textContent='Telegram connected. Return to Grok.';}}catch(x){statusBox.textContent=x.message;}};
document.getElementById('password').onsubmit=async e=>{e.preventDefault();statusBox.textContent='Completing sign-in…';try{await post('auth/password',{password:document.getElementById('twofa').value});document.getElementById('password').hidden=true;statusBox.textContent='Telegram connected. Return to Grok.';}catch(x){statusBox.textContent=x.message;}};
</script></body></html>"""

def _sid(request: Request) -> str | None:
    return request.cookies.get(AUTH_COOKIE)

def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    return bool(origin) and urlparse(origin).netloc == urlparse(PUBLIC_BASE_URL).netloc

async def _require_client():
    client = await telegram_service.get_client()
    if not await client.is_user_authorized():
        raise RuntimeError("Telegram is not authenticated; open telegram_get_auth_url first")
    return client

async def _finish_login(state: dict[str, Any]) -> None:
    client: TelegramClient = state["client"]
    session_value = client.session.save()
    _save_session(session_value)
    await client.disconnect()
    os.environ["TELEGRAM_SESSION"] = session_value
    os.environ.pop("TELEGRAM_SESSION_PATH", None)
    if getattr(telegram_service, "client", None) is not None:
        await telegram_service.disconnect()
        telegram_service.client = None
    pending.pop(state["sid"], None)
    _audit("telegram.login.success")

async def auth_page(request: Request) -> Response:
    sid = _sid(request) or secrets.token_urlsafe(32)
    response = HTMLResponse(AUTH_HTML, headers={"Cache-Control":"no-store","Pragma":"no-cache","X-Frame-Options":"DENY","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"})
    response.set_cookie(AUTH_COOKIE, sid, httponly=True, secure=PUBLIC_BASE_URL.startswith("https://"), samesite="strict", max_age=900, path="/")
    return response

async def auth_start(request: Request) -> Response:
    if not _origin_ok(request):
        return JSONResponse({"error":"Invalid origin"}, status_code=403)
    sid = _sid(request)
    if not sid:
        return JSONResponse({"error":"Open the authentication page first"}, status_code=400)
    data = await request.json()
    phone = str(data.get("phone","")).strip()
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
        return JSONResponse({"error":"Invalid international phone number"}, status_code=400)
    async with pending_lock:
        old = pending.pop(sid, None)
        if old:
            await old["client"].disconnect()
        client = TelegramClient(StringSession(), int(os.environ["TELEGRAM_API_ID"]), os.environ["TELEGRAM_API_HASH"])
        await client.connect()
        try:
            sent = await client.send_code_request(phone)
        except Exception:
            await client.disconnect()
            _audit("telegram.login.code_request_failed")
            raise
        pending[sid] = {"sid":sid,"client":client,"phone":phone,"phone_code_hash":sent.phone_code_hash,"created":time.time(),"attempts":0}
    _audit("telegram.login.code_requested")
    return JSONResponse({"ok":True,"message":"Telegram code sent. Enter it on this page."})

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
    await _finish_login(state)
    return JSONResponse({"ok":True,"connected":True})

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
    await _finish_login(state)
    return JSONResponse({"ok":True,"connected":True})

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
    rows = await telegram_service.list_dialogs(limit=limit)
    return rows

@mcp.tool()
async def telegram_search_messages(chat: str, query: str, limit: int = 30) -> list[dict[str, Any]]:
    """Search message history in a selected chat; read-only."""
    if not query.strip() or len(query)>200 or not 1 <= limit <= 100:
        raise ValueError("Invalid query or limit")
    return await telegram_service.search_messages(bot_username=chat,query=query,limit=limit)

@mcp.tool()
async def telegram_get_chat_history(chat: str, limit: int = 30) -> list[dict[str, Any]]:
    """Read recent messages in a selected chat; read-only."""
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    return await telegram_service.get_chat_history(bot_username=chat,limit=limit)

@mcp.tool()
async def telegram_get_mini_app_url(bot: str, message_id: int | None = None, button_text: str | None = None, start_param: str | None = None) -> dict[str, Any]:
    """Resolve a Telegram bot's real authenticated Mini App WebView URL. Read-only; does not click the launch button."""
    result = await telegram_service.get_web_app_url(bot_username=bot,message_id=message_id,button_text=button_text,start_param=start_param)
    if not result.get("web_app_url","").startswith("https://"):
        raise RuntimeError("Telegram returned a non-HTTPS Mini App URL")
    return {k:v for k,v in result.items() if k not in {"raw_url"}}

@mcp.tool()
async def telegram_open_mini_app(bot: str, message_id: int | None = None, button_text: str | None = None, start_param: str | None = None) -> dict[str, Any]:
    """Open the real authenticated Telegram Mini App WebView in an isolated browser. Does not click, submit or purchase."""
    global browser_runtime,browser,browser_context,browser_page,active_app
    result = await telegram_service.get_web_app_url(bot_username=bot,message_id=message_id,button_text=button_text,start_param=start_param)
    url = result.get("web_app_url","")
    if not url.startswith("https://"):
        raise RuntimeError("Telegram did not return a valid HTTPS Mini App URL")
    if browser is None:
        browser_runtime = await async_playwright().start()
        browser = await browser_runtime.chromium.launch(headless=True,args=["--no-sandbox"])
        browser_context = await browser.new_context(viewport={"width":1280,"height":900},locale="en-US")
        browser_page = await browser_context.new_page()
    await browser_page.goto(url,wait_until="domcontentloaded",timeout=45000)
    await browser_page.wait_for_timeout(1200)
    active_app = {"bot":bot,"app_type":result.get("app_type"),"title":await browser_page.title(),"url":url}
    _audit("miniapp.opened",bot=bot,app_type=result.get("app_type"))
    return {"opened":True,"bot":bot,"app_type":result.get("app_type"),"title":active_app["title"],"url_host":urlparse(url).hostname,"note":"Real WebView URL opened in a browser. Mini App compatibility varies; no fake Telegram initData is injected."}

@mcp.tool()
async def miniapp_snapshot() -> dict[str, Any]:
    """Read visible text and safe page metadata from the currently open Mini App."""
    if browser_page is None:
        raise RuntimeError("No Mini App is open")
    text = await browser_page.locator("body").inner_text(timeout=10000)
    return {"title":await browser_page.title(),"url_host":urlparse(browser_page.url).hostname,"visible_text":text[:16000]}

@mcp.tool()
async def miniapp_click(selector: str, purpose: str, owner_approved: bool = False) -> dict[str, Any]:
    """Click one visible Mini App element. Disabled by default; never use for financial, purchase or irreversible actions."""
    if os.environ.get("MINIAPP_ACTIONS_ENABLED","false").lower()!="true":
        raise PermissionError("Mini App actions are disabled by server policy")
    if not owner_approved or not purpose.strip():
        raise PermissionError("Explicit owner approval and a specific purpose are required")
    if browser_page is None:
        raise RuntimeError("No Mini App is open")
    locator = browser_page.locator(selector)
    if await locator.count()!=1 or not await locator.is_visible():
        raise ValueError("Selector must match exactly one visible element")
    await locator.click(timeout=10000)
    await browser_page.wait_for_timeout(500)
    _audit("miniapp.click",bot=(active_app or {}).get("bot"),purpose=purpose[:160],selector=selector[:160])
    return {"clicked":True,"purpose":purpose,"url_host":urlparse(browser_page.url).hostname}

@mcp.tool()
async def miniapp_fill(selector: str, value: str, purpose: str, owner_approved: bool = False) -> dict[str, Any]:
    """Fill one Mini App field without submitting. Disabled by default."""
    if os.environ.get("MINIAPP_ACTIONS_ENABLED","false").lower()!="true":
        raise PermissionError("Mini App actions are disabled by server policy")
    if not owner_approved or not purpose.strip():
        raise PermissionError("Explicit owner approval and a specific purpose are required")
    if browser_page is None:
        raise RuntimeError("No Mini App is open")
    locator = browser_page.locator(selector)
    if await locator.count()!=1 or not await locator.is_visible():
        raise ValueError("Selector must match exactly one visible field")
    await locator.fill(value,timeout=10000)
    _audit("miniapp.fill",bot=(active_app or {}).get("bot"),purpose=purpose[:160],selector=selector[:160])
    return {"filled":True,"submitted":False,"purpose":purpose}

@mcp.tool()
async def telegram_send_message(chat: str, message: str, owner_approved: bool = False) -> dict[str, Any]:
    """Send a single Telegram message. Server switch and owner approval required. No bulk messaging."""
    if os.environ.get("TELEGRAM_WRITE_ENABLED","false").lower()!="true":
        raise PermissionError("Telegram message sending is disabled by server policy")
    if not owner_approved or not message.strip() or len(message)>4096:
        raise PermissionError("Approval and a message between 1 and 4096 characters are required")
    result = await telegram_service.send_message(bot_username=chat,text=message)
    _audit("telegram.message.sent",chat=chat[:128],message_length=len(message))
    return {"sent":True,"result":result}

async def _health(request: Request) -> Response:
    return JSONResponse({"ok":True,"service":"telegram-agent-gateway","telegram_session_present":SESSION_FILE.exists()})

async def _shutdown() -> None:
    global browser_runtime,browser,browser_context,browser_page
    if browser is not None:
        await browser.close()
    if browser_runtime is not None:
        await browser_runtime.stop()
    await telegram_service.disconnect()

app = mcp.streamable_http_app()
app.add_route("/auth",auth_page,methods=["GET"])
app.add_route("/auth/start",auth_start,methods=["POST"])
app.add_route("/auth/code",auth_code,methods=["POST"])
app.add_route("/auth/password",auth_password,methods=["POST"])
app.add_route("/health",_health,methods=["GET"])
app.router.add_event_handler("shutdown",_shutdown)
app.add_middleware(CORSMiddleware,allow_origins=["*"],allow_methods=["GET","POST","OPTIONS"],allow_headers=["*"])

class SecretPathASGI:
    def __init__(self,inner:Any):
        self.inner=inner
        self.prefix=f"/s/{MCP_PATH_SECRET}"
    async def __call__(self,scope:dict[str,Any],receive:Any,send:Any)->None:
        if scope["type"]=="http":
            path=scope.get("path","")
            if path=="/health":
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
