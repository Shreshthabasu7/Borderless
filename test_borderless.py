from time import time
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from io import BytesIO, StringIO
import json
import unittest
from unittest.mock import patch

import borderless
import live_rates


def transfer_record(fee=200000):
    return {
        "meta": {"fee": fee, "err": None},
        "transaction": {"signatures": ["example"], "message": {"instructions": [{
            "programId": live_rates.TOKEN_PROGRAM,
            "parsed": {"type": "transferChecked", "info": {
                "mint": live_rates.USDC_MINT, "source": "alice", "destination": "bob",
                "tokenAmount": {"amount": "1000000"},
            }},
        }]}},
    }


def sample_block(timestamp, record):
    return {"blockTime": timestamp, "parentSlot": 10, "transactions": [record]}


class BorderlessTests(unittest.TestCase):
    @patch("live_rates.urlopen")
    def test_comparison_uses_the_solana_fee(self, open_url):
        # Synthetic response with a large fee so the effect is visible in cents.
        open_url.side_effect = [
            BytesIO(b'{"result":11}'),
            BytesIO(json.dumps({"result": sample_block(int(time()), transfer_record())}).encode()),
            BytesIO(b'{"base":"USD","quote":"INR","rate":100.5,"date":"2026-11-30"}'),
            BytesIO(b'{"data":{"base":"SOL","currency":"USD","amount":"200.00"}}'),
        ]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(borderless.main(["1000"]), 0)

        request = json.loads(open_url.call_args_list[0].args[0].data)
        self.assertEqual(request["method"], "getSlot")
        lookup = json.loads(open_url.call_args_list[1].args[0].data)
        self.assertEqual(lookup["method"], "getBlock")
        self.assertIn("https://explorer.solana.com/tx/example", output.getvalue())
        self.assertIn("200,000 lamports", output.getvalue())
        self.assertIn("$2.04", output.getvalue())
        self.assertIn("$997.96", output.getvalue())
        self.assertEqual(open_url.call_args_list[2].args[0], live_rates.FX_URL)
        self.assertEqual(open_url.call_args_list[3].args[0], live_rates.SOL_PRICE_URL)
        self.assertIn("91.5081 INR/USD", output.getvalue())
        self.assertIn("$200.00 USD per SOL (live Coinbase spot)", output.getvalue())
        self.assertIn("$40.00 outgoing + $5.00 incoming + 2% of $1,000.00 ($20.00)", output.getvalue())
        self.assertRegex(output.getvalue(), r"Western Union +\$91\.28 +\$908\.72")

    @patch("live_rates.urlopen", side_effect=TimeoutError)
    def test_lookup_failure_keeps_other_estimates(self, _open_url):
        output = StringIO()
        with redirect_stdout(output):
            borderless.main(["1000"])
        for text in ("USDC on Solana", "$65.00", "Western Union", "Solana lookup failed"):
            self.assertIn(text, output.getvalue())
        self.assertRegex(output.getvalue(), r"USDC on Solana +Unavailable")
        self.assertRegex(output.getvalue(), r"Western Union +Unavailable")

    @patch("borderless.read_sol_price", return_value=Decimal("100"))
    @patch("borderless.read_exchange_rate", return_value=(Decimal("100"), "2026-11-30"))
    @patch("live_rates.urlopen", side_effect=TimeoutError)
    def test_only_solana_is_down(self, _open_url, _fx, _price):
        output = StringIO()
        with redirect_stdout(output):
            borderless.main(["1000"])
        self.assertRegex(output.getvalue(), r"USDC on Solana +Unavailable")
        self.assertRegex(output.getvalue(), r"Western Union +\$86\.74")
        self.assertRegex(output.getvalue(), r"Bank wire +\$65\.00")

    @patch("live_rates.time", return_value=100000)
    @patch("live_rates.solana_rpc")
    def test_checks_24_hour_window(self, rpc, _clock):
        for timestamp in (13599, 100001, None):
            with self.subTest(timestamp=timestamp):
                block = sample_block(timestamp, transfer_record())
                rpc.side_effect = ([11] + [block] * 12) * len(live_rates.SOLANA_SERVERS)
                with self.assertRaises(RuntimeError):
                    live_rates.read_solana_fee()
        rpc.side_effect = [11, sample_block(13600, transfer_record())]
        self.assertEqual(live_rates.read_solana_fee()[0], 200000)

    @patch("live_rates.solana_rpc")
    def test_backup_server_recovers_after_primary_rejects_block(self, rpc):
        block = sample_block(int(time()), transfer_record())
        rpc.side_effect = [11, ValueError("rate limited"), 22, block]
        self.assertEqual(live_rates.read_solana_fee()[0], 200000)
        servers = [call.args[0] for call in rpc.call_args_list]
        primary, backup = live_rates.SOLANA_SERVERS
        self.assertEqual(servers, [primary, primary, backup, backup])

    @patch("live_rates.solana_rpc")
    def test_skips_incomplete_record_in_same_block(self, rpc):
        block = sample_block(int(time()), transfer_record())
        block["transactions"].append({"meta": {"err": None, "fee": 5000}})
        rpc.side_effect = [11, block]
        self.assertEqual(live_rates.read_solana_fee()[0], 200000)

    def test_ignores_invalid_or_unrelated_payments(self):
        for fee in (None, True, -1):
            self.assertFalse(live_rates.direct_usdc_transfer(transfer_record(fee)))
        record = transfer_record()
        record["meta"]["err"] = "failed"
        self.assertFalse(live_rates.direct_usdc_transfer(record))
        record = transfer_record()
        ix = record["transaction"]["message"]["instructions"][0]
        ix["parsed"]["info"]["mint"] = "other token"
        self.assertFalse(live_rates.direct_usdc_transfer(record))

    def test_plain_transfer_checks_source_mint(self):
        record = transfer_record()
        msg = record["transaction"]["message"]
        msg["accountKeys"] = [{"pubkey": "alice"}]
        ix = msg["instructions"][0]
        ix["parsed"] = {"type": "transfer", "info": {
            "source": "alice", "destination": "bob", "amount": "1000"}}
        record["meta"]["preTokenBalances"] = [{"accountIndex": 0, "mint": live_rates.USDC_MINT}]
        self.assertTrue(live_rates.direct_usdc_transfer(record))
        record["meta"]["preTokenBalances"][0]["mint"] = "other token"
        self.assertFalse(live_rates.direct_usdc_transfer(record))

    @patch("live_rates.urlopen")
    def test_invalid_amount_never_contacts_solana(self, open_url):
        for value in ("0", "-1", "NaN", "Infinity", "10.001", "abc"):
            with self.subTest(value=value), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as error:
                    borderless.main([value])
                self.assertEqual(error.exception.code, 2)
        open_url.assert_not_called()

    def test_fee_can_exceed_budget(self):
        _, bank_cost = borderless.compare(Decimal("1.00"), None)[0]
        self.assertGreater(bank_cost, Decimal("1.00"))
        _, western_union_cost = borderless.compare(Decimal("1.00"), None, Decimal("100"))[1]
        self.assertEqual(western_union_cost, Decimal("1.99"))


if __name__ == "__main__":
    unittest.main()
