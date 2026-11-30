"""Compare the estimated cost of sending money from the U.S. to India."""

import argparse
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from live_rates import read_exchange_rate, read_sol_price, read_solana_fee

LAMPORTS_PER_SOL = 1_000_000_000
CENT = Decimal("0.01")
WESTERN_UNION_RATE = Decimal("91.5081")
WESTERN_UNION_FEE = Decimal("1.99")
WIRE_OUTGOING_FEE = Decimal("40")
WIRE_INCOMING_FEE = Decimal("5")
TRADE_FEE_RATE = Decimal("0.001")
WIRE_MARKUP = Decimal("0.02")


def parse_amount(value):
    try:
        amount = Decimal(value)
        if amount.is_finite() and CENT <= amount <= 1_000_000:
            rounded = amount.quantize(CENT)
            if amount == rounded:
                return rounded
    except InvalidOperation:
        pass
    raise argparse.ArgumentTypeError("Enter $0.01 to $1,000,000 in whole cents.")


def usdc_after_purchase(budget):
    """Model buying USDC at $1 each, with the buy fee taken from the budget."""
    return budget * (1 - TRADE_FEE_RATE)


def compare(amount, fee_lamports, reference_rate=None, sol_price=None):
    # Bank wire: two flat fees plus a percentage of the starting budget.
    bank_cost = WIRE_OUTGOING_FEE + WIRE_INCOMING_FEE + amount * WIRE_MARKUP

    # Western Union: compare the rupees received with their value in dollars.
    western_union_cost = None
    if reference_rate is not None:
        dollars_to_convert = max(amount - WESTERN_UNION_FEE, 0)
        rupees_received = dollars_to_convert * WESTERN_UNION_RATE
        exchange_cost = dollars_to_convert - rupees_received / reference_rate
        western_union_cost = WESTERN_UNION_FEE + exchange_cost

    # USDC: add the buy fee, the Solana network fee, and the sell fee.
    solana_cost = None
    if fee_lamports is not None and sol_price is not None:
        transfer_usdc = usdc_after_purchase(amount)
        buy_fee = amount - transfer_usdc
        network_fee = fee_lamports * sol_price / LAMPORTS_PER_SOL
        sell_fee = transfer_usdc * TRADE_FEE_RATE
        solana_cost = buy_fee + network_fee + sell_fee

    return [
        ("Bank wire", bank_cost),
        ("Western Union", western_union_cost),
        ("USDC on Solana", solana_cost),
    ]


def money(value):
    """Show a dollar amount with commas and two decimal places."""
    return f"${value:,.2f}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("amount", type=parse_amount, help="transfer budget in USD")
    amount = parser.parse_args(argv).amount

    try:
        fee_lamports, transfer_time, signature = read_solana_fee()
    except RuntimeError as error:
        solana_error = str(error)
        fee_lamports = None
    try:
        reference_rate, rate_date = read_exchange_rate()
    except RuntimeError:
        reference_rate, rate_date = None, None
    try:
        sol_price = read_sol_price()
    except RuntimeError:
        sol_price = None

    print(f"Borderless | U.S. to India | Budget: ${amount:,.2f} USD")
    print("Modeled estimates. Table amounts are USD equivalent.")
    print("Method".ljust(18), "Est. cost".rjust(12), "Est. received".rjust(16))
    for name, cost in compare(amount, fee_lamports, reference_rate, sol_price):
        if cost is None:
            cost_text = "Unavailable"
            received_text = "-"
        else:
            cost = cost.quantize(CENT, rounding=ROUND_HALF_UP)
            cost_text = money(cost)
            received_text = money(amount - cost)
            if cost >= amount:
                received_text = "Infeasible"
        print(name.ljust(18), cost_text.rjust(12), received_text.rjust(16))

    markup = (amount * WIRE_MARKUP).quantize(CENT, rounding=ROUND_HALF_UP)
    print(
        f"\nWire model: ${WIRE_OUTGOING_FEE:.2f} outgoing + ${WIRE_INCOMING_FEE:.2f} incoming "
        f"+ {WIRE_MARKUP:.0%} of ${amount:,.2f} (${markup:,.2f})."
    )
    print(f"Western Union model: {WESTERN_UNION_RATE} INR/USD and a ${WESTERN_UNION_FEE} fee.")
    if reference_rate is None:
        print("\nWestern Union estimate unavailable: USD-to-INR lookup failed.")
    else:
        print(f"USD/INR reference: {reference_rate} (Frankfurter, {rate_date}).")
    print(f"USDC model: buy and sell fees are {TRADE_FEE_RATE:.1%} each on Binance.")
    if fee_lamports is None:
        print(solana_error)
    else:
        fee_sol = Decimal(fee_lamports) / LAMPORTS_PER_SOL
        print(f"\nFee paid on a recent USDC transfer: {fee_lamports:,} lamports ({fee_sol:.9f} SOL)")
        print("Transfer time:", transfer_time.strftime("%Y-%m-%d %H:%M:%S UTC"))
        print(f"Transaction: https://explorer.solana.com/tx/{signature}")
        if sol_price is not None:
            print(f"Network fee in USD: ${fee_sol * sol_price:.6f}")
    if sol_price is None:
        print("SOL price lookup failed. The USDC estimate is unavailable.")
    else:
        print(f"SOL price: ${sol_price:,.2f} USD per SOL (live Coinbase spot).")
    print("This is a fee estimate. No money was sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
