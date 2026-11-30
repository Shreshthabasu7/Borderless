"""Read the three public data sources used by Borderless."""

from datetime import date, datetime, timezone
from time import time
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
from urllib.request import Request, urlopen

SOLANA_SERVERS = ("https://api.mainnet.solana.com", "https://solana-rpc.publicnode.com")
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111111111"
SOL_PRICE_URL = "https://api.coinbase.com/v2/prices/SOL-USD/spot"
FX_URL = "https://api.frankfurter.dev/v2/rate/usd/inr"


def solana_rpc(server, method, params):
    request = Request(
        server,
        data=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=8) as response:
        reply = json.load(response)
    if reply.get("error"):
        raise ValueError(reply["error"].get("message", "RPC request rejected"))
    return reply["result"]


def direct_usdc_transfer(record):
    """Match one successful USDC payment, optionally with priority-fee instructions."""
    meta = record.get("meta")
    if not meta or meta["err"] is not None:
        return False
    if type(meta["fee"]) is not int or meta["fee"] <= 0:
        return False

    message = record["transaction"]["message"]
    payment = []
    for ix in message["instructions"]:
        if ix["programId"] == COMPUTE_BUDGET or ix.get("program") == "spl-memo":
            continue
        if ix.get("program") == "spl-associated-token-account":
            if ix.get("parsed", {}).get("type") in ("create", "createIdempotent"):
                continue
        payment.append(ix)
    if len(payment) != 1 or payment[0]["programId"] != TOKEN_PROGRAM:
        return False

    parsed = payment[0].get("parsed", {})
    info = parsed.get("info", {})
    if info.get("source") == info.get("destination"):
        return False
    if parsed.get("type") == "transferChecked":
        return info["mint"] == USDC_MINT and int(info["tokenAmount"]["amount"]) > 0
    if parsed.get("type") == "transfer" and int(info["amount"]) > 0:
        # Plain transfers omit the mint. Match the source account to its pre-transfer balance.
        for balance in meta.get("preTokenBalances", []):
            account = message["accountKeys"][balance["accountIndex"]]["pubkey"]
            if account == info["source"]:
                return balance["mint"] == USDC_MINT
    return False


def read_solana_fee():
    """Find a direct USDC payment in recent finalized Solana blocks."""
    failures = []
    options = {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1,
               "commitment": "finalized", "rewards": False}

    for server in SOLANA_SERVERS:
        try:
            slot = solana_rpc(server, "getSlot", [{"commitment": "finalized"}])
            for _ in range(12):
                block = solana_rpc(server, "getBlock", [slot, options])
                if not block:
                    raise ValueError(f"Block {slot} is unavailable")
                timestamp = block["blockTime"]
                if type(timestamp) is int and 0 <= time() - timestamp <= 86400:
                    for record in reversed(block["transactions"]):
                        # One incomplete transaction should not hide the other transfers.
                        try:
                            if direct_usdc_transfer(record):
                                signature = record["transaction"]["signatures"][0]
                                when = datetime.fromtimestamp(timestamp, timezone.utc)
                                return record["meta"]["fee"], when, signature
                        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
                            continue
                slot = block["parentSlot"]
            failures.append(f"{server}: no matching transfer in the blocks checked")
        except (OSError, HTTPException, KeyError, AttributeError, TypeError, ValueError) as error:
            failures.append(f"{server}: {str(error) or type(error).__name__}")

    raise RuntimeError("Solana lookup failed. " + " | ".join(failures))


def read_exchange_rate():
    """Return the latest published USD-to-INR reference rate and its date."""
    try:
        with urlopen(FX_URL, timeout=8) as response:
            data = json.load(response, parse_float=Decimal)
        rate = Decimal(str(data["rate"]))
        rate_date = date.fromisoformat(data["date"])
        if (data["base"], data["quote"]) != ("USD", "INR"):
            raise ValueError("Unexpected currency pair")
        if not rate.is_finite() or rate <= 0:
            raise ValueError("Invalid exchange rate")
    except (OSError, HTTPException, KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise RuntimeError("Could not read the USD-to-INR reference rate") from error
    return rate, rate_date.isoformat()


def read_sol_price():
    """Return Coinbase's current SOL spot price in USD."""
    try:
        with urlopen(SOL_PRICE_URL, timeout=8) as response:
            data = json.load(response)["data"]
        price = Decimal(str(data["amount"]))
        if (data["base"], data["currency"]) != ("SOL", "USD"):
            raise ValueError("Unexpected currency pair")
        if not price.is_finite() or price <= 0:
            raise ValueError("Invalid SOL price")
    except (OSError, HTTPException, KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise RuntimeError("Could not read the SOL spot price") from error
    return price
