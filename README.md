# Borderless

Borderless compares the estimated cost of sending money from the U.S. to India by bank wire, Western Union, or USDC on Solana.

## Run and test

Open Terminal in this folder. Use Python 3.9 or newer. The demo needs internet access. The tests run locally, and there are no packages to install.

```sh
python3 borderless.py 500      # Compare a $500 transfer
python3 -m unittest -v         # Run the 10 automated tests
```

## Fee model

| Method | How Borderless estimates the cost |
|---|---|
| Bank wire | $40 outgoing fee + $5 incoming fee + 2% of the budget |
| Western Union | $1.99 fee + the exchange-rate difference between the modeled ₹91.5081 per dollar and the current exchange rate |
| USDC on Solana | 0.1% modeled Binance buy fee + the fee paid on a recent USDC transfer + 0.1% modeled Binance sell fee |

Provider fees are modeled estimates. Actual costs can vary with provider pricing, exchange withdrawal fees, taxes, and account setup.

## Architecture

`borderless.py` validates the amount, calculates the three estimates, and prints the comparison. `live_rates.py` reads the USD/INR rate from Frankfurter, the SOL price from Coinbase, and the fee from a successful USDC transfer in the last 24 hours. 

## Security

Borderless reads public data over HTTPS. It requires no credentials or private keys and never signs or sends a transaction. External services can return incomplete or inaccurate data. The app checks the transfer and timestamp.

## Demo

![Demo Screenshot](image-1.png)

**Functional Front End bounty.** The CLI shows a fee breakdown for each route and keeps available results visible during a lookup failure. [Demo and test evidence](BOUNTY-EVIDENCE.txt)
