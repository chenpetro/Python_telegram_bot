import os
import logging
import httpx

from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN env var.")

# Optional: if your exchangerate.host plan requires an access key, set this env var.
EXCHANGE_KEY = os.getenv("EXCHANGERATE_HOST_KEY")  # may be None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

RESTCOUNTRIES_URL = "https://restcountries.com/v3.1/name/{name}"
EXCHANGE_CONVERT_URL = "https://api.exchangerate.host/convert"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send me a country name (e.g., 'Japan') or 'Country amount' (e.g., 'Japan 100').\n"
        "I’ll reply with the capital and convert the currency to USD."
    )


def pick_currency(currencies_obj: dict) -> tuple[str, str]:
    """
    REST Countries returns currencies as an object keyed by currency code:
    { "JPY": { "name": "Japanese yen", "symbol": "¥" }, ... }
    We'll pick the first one.
    """
    code = next(iter(currencies_obj.keys()))
    name = currencies_obj[code].get("name", code)
    return code, name


async def country_info(country_name: str) -> dict:
    # Use fields filtering (name, capital, currencies) [page:1]
    params = {"fields": "name,capital,currencies"}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(RESTCOUNTRIES_URL.format(name=country_name), params=params)
        r.raise_for_status()
        data = r.json()

    # REST Countries returns a list; take the first match
    if not data:
        raise ValueError("No country found")

    c = data[0]
    common_name = c["name"]["common"]
    capital = (c.get("capital") or ["(no capital listed)"])[0]
    currency_code, currency_name = pick_currency(c["currencies"])
    return {
        "name": common_name,
        "capital": capital,
        "currency_code": currency_code,
        "currency_name": currency_name,
    }


async def convert_to_usd(from_code: str, amount: float) -> dict:
    # exchangerate.host convert endpoint supports from/to/amount [page:2]
    params = {"from": from_code, "to": "USD", "amount": amount}
    if EXCHANGE_KEY:
        params["access_key"] = EXCHANGE_KEY  # required on some plans [page:2]

    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(EXCHANGE_CONVERT_URL, params=params)
        r.raise_for_status()
        data = r.json()

    # Typical response includes "result" and "info" fields [page:2]
    if not data.get("success", True) and "error" in data:
        raise ValueError(data["error"].get("info", "Conversion failed"))

    return {
        "result": data.get("result"),
        "rate": (data.get("info") or {}).get("quote"),
    }


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if not text:
        return

    # Parse: "Country" or "Country 123.45"
    parts = text.split()
    amount = None

    if len(parts) >= 2:
        try:
            amount = float(parts[-1].replace(",", "."))
            country = " ".join(parts[:-1])
        except ValueError:
            country = text
    else:
        country = text

    try:
        info = await country_info(country)
    except httpx.HTTPStatusError:
        await update.message.reply_text("I couldn't find that country. Try a different spelling.")
        return
    except Exception:
        await update.message.reply_text("Something went wrong looking up the country.")
        return

    # If user didn’t specify amount, convert 1 unit to USD (shows rate)
    if amount is None:
        amount = 1.0

    try:
        conv = await convert_to_usd(info["currency_code"], amount)
    except Exception:
        # Still show capital/currency even if conversion API fails
        await update.message.reply_text(
            f"Country: {info['name']}\n"
            f"Capital: {info['capital']}\n"
            f"Currency: {info['currency_name']} ({info['currency_code']})\n"
            f"USD conversion: unavailable right now."
        )
        return

    # Format reply
    result = conv["result"]
    rate = conv["rate"]

    if rate is not None and amount == 1.0:
        usd_line = f"1 {info['currency_code']} ≈ {rate:.6f} USD"
    else:
        usd_line = f"{amount:g} {info['currency_code']} ≈ {result:.2f} USD"

    await update.message.reply_text(
        f"Country: {info['name']}\n"
        f"Capital: {info['capital']}\n"
        f"Currency: {info['currency_name']} ({info['currency_code']})\n"
        f"{usd_line}"
    )


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()


if __name__ == "__main__":
    main()
