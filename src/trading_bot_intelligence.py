from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

_SIGNAL_GROUPS: dict[str, tuple[str, ...]] = {
    "market_data": (r"\b(price|prices|market|chart|ticker|ohlc|candlestick|volume|order book)\b", r"السعر|الأسعار|السوق|شمعة|حجم التداول"),
    "signals": (r"\b(signal|signals|long|short|entry|take.?profit|stop.?loss|buy|sell)\b", r"إشارة|إشارات|شراء|بيع|وقف الخسارة|جني الأرباح"),
    "spot_trading": (r"\b(spot|swap|exchange|convert|trade|trading)\b", r"فوري|تداول|تحويل العملات"),
    "derivatives": (r"\b(futures|perpetual|leverage|margin|liquidation|funding rate)\b", r"العقود الآجلة|رافعة|هامش|تصفية"),
    "portfolio": (r"\b(balance|wallet|portfolio|positions|open orders|pnl|profit)\b", r"الرصيد|المحفظة|المراكز|الأرباح"),
    "automation": (r"\b(copy.?trade|grid.?bot|dca|trailing stop|auto.?trade|bot settings)\b", r"نسخ التداول|تداول آلي|إعدادات البوت"),
    "deposit_withdrawal": (r"\b(deposit|withdraw|cash.?out|top.?up)\b", r"إيداع|سحب"),
}
_SENSITIVE = re.compile(
    r"\b(seed phrase|recovery phrase|private key|secret key|mnemonic|2fa code|one.?time password)\b"
    r"|عبارة الاسترداد|المفتاح الخاص|عبارة الاستعادة|رمز التحقق",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)


def _flatten_text(value: Any) -> str:
    chunks: list[str] = []
    if isinstance(value, str):
        chunks.append(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if key in {"text", "message", "description", "about", "title", "username", "url", "command"}:
                chunks.append(_flatten_text(item))
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        for item in value:
            chunks.append(_flatten_text(item))
    return " ".join(chunk for chunk in chunks if chunk)


def analyze_trading_bot_surface(bot_info: Mapping[str, Any], messages: Sequence[Any]) -> dict[str, Any]:
    """Return heuristic discovery signals only; never claims verified trading support."""
    text = _flatten_text(bot_info) + " " + _flatten_text(messages)
    signals = [
        name for name, patterns in _SIGNAL_GROUPS.items()
        if any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)
    ]
    sensitive = bool(_SENSITIVE.search(text))
    urls = sorted(set(_URL.findall(text)))
    return {
        "classification": "trading_related" if signals else "unknown",
        "candidate_capabilities": signals,
        "sensitive_credential_request_detected": sensitive,
        "external_urls": urls[:20],
        "evidence_scope": "bot profile and recent message text only",
        "confidence": "low",
        "limitations": [
            "Keyword signals are discovery hints, not proof that a feature exists or works.",
            "No button was clicked, form submitted, API invoked, or financial action performed.",
            "Review the bot operator, destination domains, terms, and account permissions before use.",
        ],
    }
