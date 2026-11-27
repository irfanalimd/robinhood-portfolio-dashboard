# Robinhood Portfolio Dashboard

A private, local dashboard for your stock portfolio. Export your activity CSV from
Robinhood, point this at it, and get the charts portfolio trackers usually show:
value over time, return vs the S&P 500, drawdowns, allocation, gain/loss by
holding, monthly returns, dividends and risk stats.

It runs on your own computer at `127.0.0.1`. There is no account, no upload and
no cloud service.

![Dashboard, light theme](docs/screenshot.png)

<details>
<summary>Dark theme</summary>

![Dashboard, dark theme](docs/screenshot-dark.png)
</details>

*Screenshots use the fictional portfolio in `examples/sample-activity.csv`.*

## Quick start

You need **Python 3.9+** and nothing else. There are no packages to install.

```sh
git clone https://github.com/irfanalimd/robinhood-portfolio-dashboard.git
cd robinhood-portfolio-dashboard

# try it with the fictional sample portfolio
python3 server.py examples/sample-activity.csv

# or with your own export
python3 server.py ~/Downloads/your-robinhood-activity.csv
```

Your browser opens at <http://127.0.0.1:8765>. After that you can also drag a new
CSV onto the page, or use **Load CSV**. The last file you loaded is remembered,
so next time a plain `python3 server.py` is enough.

## Getting your CSV from Robinhood

1. In the Robinhood app or website, go to **Account → Reports & statements → Reports**.
2. Request an **account activity** report for the full date range, starting from
   the day you opened the account.
3. Robinhood emails you a link when the CSV is ready, usually within a few hours.

Request the full history, not just recent months. Positions and cost basis are
rebuilt from every buy and sell, so missing early trades give wrong numbers.

## What you get

| Section | What it shows |
| --- | --- |
| **Summary** | Total value, today's change, all-time gain, net deposits, unrealized and realized gains, dividends |
| **vs S&P 500** | What the same deposits would be worth if they had gone into SPY on the same days |
| **Portfolio value** | Value over time against net deposits and the S&P 500 equivalent, from 1M to ALL |
| **Return vs S&P 500** | Time-weighted return, so your stock picks are compared fairly with the index |
| **Drawdown** | How far below its previous high the portfolio has been |
| **Allocation** | Weight of each holding, plus individual stocks vs ETFs vs cash |
| **Value by holding** | Stacked history of each position's market value |
| **Gain / loss by holding** | Unrealized + realized + dividends, best to worst |
| **Monthly** | Deposits, dividends and a grid of monthly returns |
| **Holdings table** | Sortable: price, day change, shares, average cost, value, weight, P/L, 90-day trend |
| **Risk & return** | Volatility, Sharpe, Sortino, max drawdown, beta, correlation, best/worst day |

There are no individual trade lists. Light and dark themes are included, and the
page works on a phone.

## How the numbers are calculated

- **Cost basis** uses average cost per share.
- **Time-weighted return** links daily returns with deposits and withdrawals taken out. It measures the investments, not when you added money.
- **Annualized return (XIRR)** is your money-weighted personal rate of return.
- **Stock splits** are read from market data, and every trade is converted to post-split shares. Robinhood's own `SPL` rows are ignored so a split is never counted twice.
- **Benchmark** is SPY price return.
- **Prices** are daily closes from Yahoo Finance, cached in `data/cache/` for 15 minutes. Use **Refresh** to fetch new ones.

Robinhood transaction codes it understands:

| Code | Treated as |
| --- | --- |
| `Buy`, `Sell` | Trades |
| `ACH`, `DCF`, `RTP`, `XENT`, `XENT_CC` (card cash back) | Deposits and withdrawals |
| `CDIV`, `MDIV` | Dividends |
| `NRAT`, `DTAX` | Dividend tax withheld |
| `GOLD`, `GMPC` | Fees and fee credits |
| `INT`, `SLIP` | Interest and stock-lending income |
| `REC` | Shares received with no cost, such as stock rewards |
| `SPL` | Ignored, because splits come from market data |

## Other brokers

Any CSV with columns for **date**, **symbol**, **action** (buy/sell/deposit…),
**quantity** and **amount** (or **price**) usually works. Column names are
matched loosely, so `Trade Date`, `Symbol`, `Shares` and `Total` are all fine.
If the file has no deposits, each purchase is treated as new money.

## Privacy

- The server only listens on `127.0.0.1`, so other devices can't reach it.
- Your CSV is copied to `data/current.csv` on your machine. It is never uploaded anywhere, and `data/` is git-ignored.
- The only outgoing requests are to Yahoo Finance, and they contain only ticker symbols.
- The charting library ([Apache ECharts](https://echarts.apache.org), Apache-2.0) is bundled in `static/`, so the page loads nothing from a CDN.

## Options

```
python3 server.py [csv] [--port 8765] [--no-open]
```

Add `?theme=dark` or `?theme=light` to the URL to force a theme. The moon button toggles it too.

## Limitations

- US-listed stocks and ETFs only. Options and crypto are not supported (Robinhood exports crypto separately).
- If your CSV ends before today, holdings are assumed unchanged since the last activity, and the page tells you so.
- Prices come from Yahoo Finance's public endpoint, which is unofficial and meant for personal use.

This is a personal tool, not financial advice.

## License

MIT. See [LICENSE](LICENSE).
