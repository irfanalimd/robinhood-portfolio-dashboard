# robinhood-portfolio-dashboard

Robinhood's app shows you a single line going up or down. I wanted to know a bit
more than that: am I actually beating the S&P 500, how much of my "gain" is just
money I deposited, which positions are dragging me down. So I made this.

You export your account activity from Robinhood as a CSV, run one Python
command, and a dashboard opens in your browser. It all runs on your own machine.
Nothing gets uploaded anywhere.

![screenshot](docs/screenshot.png)

(That's a made-up portfolio from `examples/sample-activity.csv`, not mine.)

## Running it

All you need is Python 3.9 or newer. There's nothing to pip install.

```sh
git clone https://github.com/irfanalimd/robinhood-portfolio-dashboard.git
cd robinhood-portfolio-dashboard
python3 server.py examples/sample-activity.csv
```

That starts it with the sample data, so you can poke around first. When you have
your own export, run:

```sh
python3 server.py path/to/your-activity.csv
```

It opens at http://127.0.0.1:8765. You can also drag a CSV onto the page to swap
files. It remembers the last one, so after the first time `python3 server.py` is
enough.

## Getting the CSV out of Robinhood

In the app or on the website, go to Account → Reports & statements → Reports and
request an account activity report. Choose the whole history, starting from when
you opened the account. If you only export the last few months, it can't work out
your cost basis properly. Robinhood emails you when the file is ready, which
usually takes a few hours.

## What's on the page

- Total value, today's change, and how much you're up overall
- Your value over time, next to how much you've deposited
- What you'd have if every deposit had gone into SPY instead
- Your returns against the S&P 500, with deposits taken out so it's a fair comparison
- Drawdowns, meaning how far below your previous high you've been
- Allocation by holding, and stocks vs ETFs vs cash
- Gain or loss per holding, monthly returns, deposits and dividends
- A holdings table you can sort by any column
- Some risk numbers: volatility, Sharpe, beta, max drawdown, best and worst days

It deliberately doesn't list every trade. There's a dark mode (the moon button),
and it works fine on a phone.

## A few notes on the math

Cost basis is average cost. "Time-weighted return" is the number to compare
against the index, because it ignores when you happened to add money. "Annualized
return" is XIRR, your personal rate of return, which does depend on deposit
timing. Stock splits are handled using market data, so trades before a split are
converted to post-split shares. Robinhood's own split rows are skipped so splits
don't get counted twice.

Prices are daily closes from Yahoo Finance. They're cached for 15 minutes; hit
Refresh to fetch new ones.

## Privacy

The server only listens on 127.0.0.1, so nothing else on your network can see
it. Your CSV gets copied to `data/current.csv`, which is git-ignored. The only
thing that ever leaves your computer is the list of ticker symbols, sent to Yahoo
to look up prices. The chart library (Apache ECharts) is bundled in the repo, so
the page doesn't load anything from a CDN.

## Other brokers

It's built around Robinhood's format, but it'll usually cope with other CSVs too,
as long as there are columns for date, symbol, action (buy/sell), quantity and
amount or price. If your file has no deposit rows, it treats each buy as new money
going in.

## Things it doesn't do

Options and crypto aren't supported. If your CSV stops before today, it assumes
you haven't traded since then, and the page shows a note saying so. Yahoo's price
endpoint is unofficial, so it could break someday.

Not financial advice, obviously. MIT licensed.
