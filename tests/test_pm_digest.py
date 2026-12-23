import unittest
from unittest.mock import patch
from test_bot_bridge import GROUP, LEASE_A, LEASE_B, OUTBOX_A, OUTBOX_B, SENDER, FakeBackend, bridge, delivery, profile_home

PARAMS = {"bu": "IBS HI", "date": "2026-12-18", "stats": "19,0,1,0,17,0,0,1,0,0,0", "owner": "44"}


class PrivatePM(unittest.TestCase):
    def test_private_digest_is_fixed_and_minimal(self):
        body = bridge.render("pm.digest", PARAMS)
        self.assertIn("17 thiếu hạn", body)
        self.assertIn("STT 44", body)
        self.assertIn("3/3", body)
        self.assertIn("/bom/progress", body)
        mine = bridge.render("pm.digest", {"bu": "LBRC", "date": "2026-12-18", "missing": "5"})
        self.assertNotIn("IBS", mine)
        self.assertNotIn("/bom/progress", mine)

    def test_strict_shape(self):
        for change in [{"owner": "44,44"}, {"late": "44"}, {"bu": "FOO"}, {"date": "2026-02-30"},
                       {"owner": "@name"}, {"owner": "44\\n"}, {"owner": False}, {"stats": "99"}, {"title": "hidden"}]:
            with self.assertRaisesRegex(ValueError, "TEMPLATE_PARAMS_INVALID"):
                bridge.render("pm.digest", PARAMS | change)

    def test_dm_only_even_for_allowed_group(self):
        with profile_home(chats=[GROUP]) as home:
            payload = dict(template="pm.digest", params=PARAMS, reply=None)
            sent = []
            backend = FakeBackend([{"deliveries": [delivery(OUTBOX_A, LEASE_A, **payload),
                                     delivery(OUTBOX_B, LEASE_B, audience="dm", chat=SENDER, **payload)], "reconcile": []}])
            with patch.object(bridge, "call_backend", side_effect=backend):
                bridge.drain_outbox(home, lambda *args: (sent.append(args[0]), 9004)[1], bridge.SendJournal(home))
            self.assertEqual(sent, [SENDER])
            self.assertEqual([r["outcome"] for r in backend.reports[0]], ["failed_permanent", "delivered"])
