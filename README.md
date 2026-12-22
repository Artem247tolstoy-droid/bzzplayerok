# bzzplayerok

Telegram seller-side inventory and order ledger.

## Scope
- No Playerok login, scraping, or bypass of platform controls.
- No Google account creation or storage of account passwords, cookies, recovery codes, or 2FA codes.
- Orders and payment confirmations are entered manually after checking the seller dashboard.
- Marking an order paid deducts stock exactly once.

## Commands
- `/start`, `/help`
- `/add SKU | title | quantity`
- `/stock`
- `/order ORDER_ID | SKU | quantity`
- `/paid ORDER_ID`
- `/complete ORDER_ID`
- `/cancel ORDER_ID`
- `/sales`
- `/status`

## Deploy on Render
1. Create a Telegram bot using @BotFather.
2. Get your numeric Telegram user ID and set it as `ADMIN_IDS`.
3. Create a Render Blueprint from this repository.
4. Set `BOT_TOKEN` and `ADMIN_IDS` in Render Environment.
5. Deploy. The worker and persistent disk require a paid Render plan.

Never commit tokens or customer credentials to GitHub.
