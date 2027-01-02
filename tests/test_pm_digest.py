import unittest
from unittest.mock import patch
from test_bot_bridge import GROUP, LEASE_A, LEASE_B, OUTBOX_A, OUTBOX_B, SENDER, FakeBackend, bridge, delivery, profile_home

PARAMS = {"bu": "IBS HI", "date": "2026-12-18", "stats": "19,0,1,0,17,0,0,1,0,0,0", "owner": "44"}


class PrivatePM(unittest.TestCase):
    @patch.dict("os.environ", {"LIBETECH_PM_WEB_ORIGIN": "https://pm.example.test"})
    def test_private_digest_is_fixed_and_minimal(self):
        body = bridge.render("pm.digest", PARAMS)
        self.assertIn("17 thiếu hạn", body)
        self.assertIn("STT 44", body)
        self.assertIn("một ghế BoM", body)
        self.assertNotIn("3/3", body)
        self.assertEqual(body.splitlines()[-1], "https://pm.example.test/bom/progress")
        mine = bridge.render("pm.digest", {"bu": "LBRC", "date": "2026-12-18", "missing": "5"})
        self.assertNotIn("IBS", mine)
        self.assertEqual(mine.splitlines()[-1], "https://pm.example.test/")

    def test_missing_origin_omits_link_for_both_audiences(self):
        for env in ({}, {"LIBETECH_PM_WEB_ORIGIN": ""}):
            with patch.dict("os.environ", env, clear=True):
                for params in (PARAMS, {"bu": "LBRC", "date": PARAMS["date"], "missing": "5"}):
                    self.assertTrue(bridge.render("pm.digest", params).endswith("trên LBROS."))
        with patch.dict("os.environ", {"LIBETECH_PM_WEB_ORIGIN": "/relative"}):
            with self.assertRaisesRegex(ValueError, "TEMPLATE_PARAMS_INVALID"):
                bridge.render("pm.digest", PARAMS)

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

    def test_idle_and_separate_waiting_sides(self):
        watch = "1:DEMO:QA-1:W:L:4:M,1:DEMO:QA-2:R:T:0:R,1:DEMO:QA-3:W:F:5:A"
        text = bridge.render("pm.digest", PARAMS | {"idleDays": "44=6", "watch": watch})
        self.assertIn("44 · 6 ngày", text)
        self.assertIn("Chờ người làm", text)
        self.assertIn("đối chiếu người làm", text)
        self.assertIn("điều phối nhận thay", text)
        self.assertIn("Chờ bên giao trả lời\n• DEMO/QA-2 · hôm nay", text)
        dm = {"bu": "LBRC", "date": PARAMS["date"]}
        self.assertIn("quá hẹn", bridge.render("pm.digest", dm | {"watch": "1:DEMO:QA-1:W:L:0:W"}))
        for invalid in ({"watch": watch}, {"idleDays": "1=2"}, {"watch": "1:DEMO:QA-1:R:L:3:W"},
                        {"watch": "1:DEMO:QA-1:W:L:2:W\n"}, {"more": "3"}):
            with self.assertRaises(ValueError):
                bridge.render("pm.digest", dm | invalid)

    def test_idle_groups_rendering_and_strict_validation(self):
        all_three = bridge.render("pm.digest", PARAMS | {
            "idleDays": "44=6",
            "idleCard": "17=4,18=5",
            "idleReported": "15=7",
        })
        self.assertIn("Chưa đổi phiên bản · STT 44 · 6 ngày", all_three)
        self.assertIn("Chưa gắn thẻ LBROS · STT 17 · 4 ngày, 18 · 5 ngày", all_three)
        self.assertIn("Bảng báo xong, chưa nghiệm thu · STT 15 · 7 ngày", all_three)

        only_card = bridge.render("pm.digest", PARAMS | {"idleCard": "17=4"})
        self.assertIn("Chưa gắn thẻ LBROS · STT 17 · 4 ngày", only_card)
        self.assertNotIn("Chưa đổi phiên bản", only_card)
        self.assertNotIn("Bảng báo xong, chưa nghiệm thu", only_card)

        only_reported = bridge.render("pm.digest", PARAMS | {"idleReported": "15=7"})
        self.assertIn("Bảng báo xong, chưa nghiệm thu · STT 15 · 7 ngày", only_reported)
        self.assertNotIn("Chưa đổi phiên bản", only_reported)
        self.assertNotIn("Chưa gắn thẻ LBROS", only_reported)

        xeca = {"bu": "XECA", "date": "2026-12-18", "stats": "8,0,0,0,0,0,0,0,0,0,0"}
        dm = {"bu": "LBRC", "date": PARAMS["date"]}
        bad_cases = [
            PARAMS | {"idleDays": "44=6", "idleCard": "44=7"},
            PARAMS | {"idleCard": "17=4", "idleReported": "17=8"},
            PARAMS | {"idleCard": "17=4,17=5"},
            PARAMS | {"idleReported": "15=0"},
            PARAMS | {"idleCard": "0=4"},
            PARAMS | {"idleReported": "15=4\n"},
            dm | {"idleCard": "17=4"},
            dm | {"idleReported": "15=7"},
            xeca | {"idleDays": "1=4,2=4,3=4", "idleCard": "4=4,5=4,6=4", "idleReported": "7=4,8=4,9=4"},
        ]
        for invalid in bad_cases:
            with self.assertRaisesRegex(ValueError, "TEMPLATE_PARAMS_INVALID"):
                bridge.render("pm.digest", invalid)

        with profile_home(chats=[GROUP]) as home:
            import uuid
            deliveries = [
                delivery(str(uuid.uuid4()), str(uuid.uuid4()), audience="dm", chat=SENDER, template="pm.digest", params=bad, reply=None)
                for bad in bad_cases[:4]
            ]
            sent = []
            backend = FakeBackend([{"deliveries": deliveries, "reconcile": []}])
            with patch.object(bridge, "call_backend", side_effect=backend):
                bridge.drain_outbox(home, lambda *args: (sent.append(args[0]), 9005)[1], bridge.SendJournal(home))
            self.assertEqual(sent, [])
            self.assertEqual([r["outcome"] for batch in backend.reports for r in batch], ["failed_permanent"] * 4)
