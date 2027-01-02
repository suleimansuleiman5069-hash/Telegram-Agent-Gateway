from __future__ import annotations

import unittest

from trading_bot_intelligence import analyze_trading_bot_surface


class TradingBotDiscoveryTests(unittest.TestCase):
    def test_detects_trading_surface_without_claiming_verification(self):
        result = analyze_trading_bot_surface(
            {"username": "@sample_bot", "description": "Crypto futures signals and market prices"},
            [{"text": "Long BTC entry 94000, stop loss 93000"}],
        )
        self.assertEqual(result["classification"], "trading_related")
        self.assertIn("market_data", result["candidate_capabilities"])
        self.assertIn("signals", result["candidate_capabilities"])
        self.assertIn("derivatives", result["candidate_capabilities"])
        self.assertEqual(result["confidence"], "low")

    def test_detects_sensitive_credential_request(self):
        result = analyze_trading_bot_surface(
            {"description": "Connect wallet using your seed phrase"},
            [],
        )
        self.assertTrue(result["sensitive_credential_request_detected"])

    def test_unknown_bot_does_not_invent_capabilities(self):
        result = analyze_trading_bot_surface({"description": "Community announcements"}, [])
        self.assertEqual(result["classification"], "unknown")
        self.assertEqual(result["candidate_capabilities"], [])

    def test_handles_arabic_trading_terms(self):
        result = analyze_trading_bot_surface(
            {"description": "إشارات تداول وإيداع وسحب"},
            [],
        )
        self.assertIn("signals", result["candidate_capabilities"])
        self.assertIn("deposit_withdrawal", result["candidate_capabilities"])


if __name__ == "__main__":
    unittest.main()
