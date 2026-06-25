# Kayak Flight Price Tracker

A personal automation tool that scrapes Kayak for round-trip flight prices on specific routes, stores the results over time, and sends email alerts when prices drop significantly below their historical average.

Built for tracking DTW (Detroit) → European hub routes while planning a trip, but configurable for any origin/destination pair.

## What it does

A Selenium-based scraper navigates Kayak's flight search results pages, extracts price and airline data, and appends it to a running CSV. A separate orchestrator script coordinates the scraper, parses saved HTML, updates the CSV, and sends two types of emails: a deal alert (triggered when a price is more than $250 below average) and a regular summary of the latest prices across all tracked routes.

Anti-detection techniques — randomized user agents, browser fingerprint spoofing, Bézier-curve mouse movements, and optional proxy rotation — are used to reduce the chance of being blocked.

## Stack

- **Python 3** — `selenium`, `beautifulsoup4`, `pandas`, `scipy`, `numpy`
- **Selenium + ChromeDriver** — headless Chrome via `webdriver-manager`
- `selenium-stealth` — browser fingerprint normalization
- `fake-useragent` — randomized user agent rotation
- SMTP email via Brevo (or any provider) for alerts

## Project structure

```
kayak-flight-tracker/
├── kayak_init.py        # Orchestrator — runs scraper, parses HTML, updates CSV, sends emails
├── kayak_light.py       # Selenium scraper — loads Kayak pages, extracts flight data
├── requirements.txt
├── .env.example
└── data/
    └── flight_price_tracker.csv   # Historical price log (DTW→FCO/MIL, Aug 2025)
```

## Setup

### Prerequisites

- Python 3.9+
- Google Chrome
- A Brevo (or compatible SMTP) account for email alerts

### Install

```bash
pip install -r requirements.txt
```

### Configure

```bash
cp .env.example .env
```

Key variables:

| Variable | Description |
|---|---|
| `SMTP_USER` / `SMTP_PASS` | SMTP credentials for alert emails |
| `SENDER_EMAIL` / `RECEIVER_EMAIL` | From / to addresses |
| `USE_PROXY` | Set `true` to route requests through a proxy |
| `PROXY_USER` / `PROXY_PASS` / `PROXY_HOST` / `PROXY_PORT` | Proxy credentials |
| `ORIGIN` | Departure airport code (e.g. `DTW`) |
| `DESTINATIONS` | Comma-separated arrival codes (e.g. `FCO,MIL`) |
| `DEPARTURE_DATES` | Comma-separated dates to check (e.g. `2025-08-01,2025-08-07`) |
| `RETURN_OFFSET` | Trip length in days (e.g. `21`) |

### Run

```bash
python kayak_init.py
```

The orchestrator will:
1. Run the Selenium scraper against each route/date combination
2. Parse saved HTML files for flight data
3. Append results to `data/flight_price_tracker.csv`
4. Send a deal alert if any price is more than `$250` below average
5. Send a price summary email with the latest results

## Sample data

`data/flight_price_tracker.csv` contains real historical price data collected during the original research period (DTW → Rome/Milan, August 2025 departures). It demonstrates the data format and gives the price-alert logic enough history to compute meaningful averages.

## Notes on preparing this for public release

This project was originally a private local tool. Before publishing, the following changes were made:

- SMTP credentials, proxy credentials, and personal email addresses that were hardcoded directly in the source have been moved to environment variables loaded from a `.env` file
- `.env` is excluded from the repo via `.gitignore` — only `.env.example` (with placeholder values) is committed
- Proxy credentials in the scraper's `__main__` block have been replaced with `os.getenv()` calls
- Search destinations and departure dates are now configurable via environment variables rather than being hardcoded
