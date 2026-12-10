# NSE Live Trade Desk

A live dashboard of rules-based **delivery (2–10 day)** and **intraday** trade ideas for NSE stocks, with
entry, stop-loss, two targets, and position sizes for any capital (₹1 L, ₹10 L, ₹1 Cr…).

> ⚠ For education and research only. This is a model, not a SEBI-registered investment adviser, and
> nothing here is investment advice. Always use a stop-loss.

## How it runs (fully unattended)

| Piece | Where | When |
|---|---|---|
| Analysis engine (`engine/`) | GitHub Actions (free) | Every trading day 8:35 AM to 3:40 PM IST, updating every minute; evening refresh at 4:15 PM |
| Data it produces (`live.json`, `briefs.json`) | `data` branch of this repo | Overwritten each minute |
| Dashboard (`docs/`) | GitHub Pages (free) | Always on; reloads data every 60 s |

Market data: **Upstox Analytics Token** (read-only, valid 1 year) when the `UPSTOX_ANALYTICS_TOKEN`
secret is set; otherwise free Yahoo Finance data (slightly delayed). News: Economic Times, Moneycontrol,
Livemint, Business Standard and Google News RSS.

## One-time setup: Upstox Analytics Token (renew once a year)

1. Log in at **https://account.upstox.com/developer/apps** with your Upstox account.
2. Open the **Analytics** tab, click **Generate Token**, then **Confirm**.
3. Click the copy icon next to the token. Don't paste it anywhere else.
4. In this repo on GitHub: **Settings → Secrets and variables → Actions → New repository secret**.
5. Name: `UPSTOX_ANALYTICS_TOKEN`. Secret: paste the token. Click **Add secret**.

The token is read-only: it can't place orders or move money. If it expires, the dashboard shows a
warning and keeps working on free data until you add a new one.

## Run a manual update

**Actions → Market engine → Run workflow** (leave "until" blank for a single update).
