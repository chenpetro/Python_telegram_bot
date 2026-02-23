import os #Used to read environment variables via os.getenv(...), e.g. TELEGRAM_BOT_TOKEN
import logging #Sets up basic logging so you can see info/errors in the console.
import httpx #Used for making async HTTP requests to REST Countries and exchangerate.host APIs.

from telegram import Update #Represents an incoming Telegram update (message, command, etc.).
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters #Application is the main bot app; CommandHandler and MessageHandler route updates to functions; ContextTypes provides type hints for handler contexts; filters helps filter incoming messages.

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Set TELEGRAM_BOT_TOKEN env var.")

EXCHANGE_KEY = os.getenv("EXCHANGERATE_HOST_KEY")  # env var name

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
) #Sets logging format and level to INFO, so you can see info and error messages in the console.

RESTCOUNTRIES_URL = "https://restcountries.com/v3.1/name/{name}" #Base URL for REST Countries API; {name} will be replaced with the country name in requests.
EXCHANGE_CONVERT_URL = "https://api.exchangerate.host/convert" #Base URL for exchangerate.host conversion endpoint, which supports from/to/amount parameters for currency conversion.


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send me a country name (e.g., 'Japan') or 'Country amount' (e.g., 'Japan 100').\n"
        "I’ll reply with the capital and convert the currency to USD."
    ) #Sends a welcome message when the user starts the bot, explaining how to use it.


def pick_currency(currencies_obj: dict) -> tuple[str, str]:
    """
    REST Countries returns currencies as an object keyed by currency code:
    { "JPY": { "name": "Japanese yen", "symbol": "¥" }, ... }
    We'll pick the first one.
    """
    code = next(iter(currencies_obj.keys()))
    name = currencies_obj[code].get("name", code)
    return code, name
    # This function takes the "currencies" object from REST Countries API response, which is a dictionary where keys are currency codes (e.g., "JPY") and values are objects containing currency details. It picks the first currency code and returns both the code and the currency name as a tuple. If the name is missing, it falls back to using the code as the name.

async def country_info(country_name: str) -> dict:
    # Use fields filtering (name, capital, currencies) [page:1]
    params = {"fields": "name,capital,currencies"}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(RESTCOUNTRIES_URL.format(name=country_name), params=params)
        r.raise_for_status()
        data = r.json()

    # REST Countries returns a list; take the first match
    if not data:
        raise ValueError("No country found") # If the API returns an empty list, we raise an error indicating that no country was found.

    c = data[0] # We take the first country from the list of results. This is a simplification; in a real application, you might want to handle multiple matches or be more specific in your search.
    
    common_name = c["name"]["common"] # We access the common name of the country from the "name" object in the API response. This is typically a user-friendly name for the country.
    
    capital = (c.get("capital") or ["(no capital listed)"])[0]
        # We try to get the capital from the "capital" field, which is a list. If it's missing or empty, we use a default message. We then take the first item from the list of capitals.
    
    currency_code, currency_name = pick_currency(c["currencies"])
        # We call the pick_currency function to extract the currency code and name from the "currencies" object in the API response.

    return {
        "name": common_name,
        "capital": capital,
        "currency_code": currency_code,
        "currency_name": currency_name,
    }
    # Finally, we return a dictionary containing the country's common name, capital, currency code, and currency name. This will be used later to format the response to the user.


async def convert_to_usd(from_code: str, amount: float) -> dict:
    
    params = {"from": from_code, "to": "USD", "amount": amount}
    # exchangerate.host API expects "from", "to", and "amount" parameters for conversion. We also include the access key if it's set in the environment variable.
    if EXCHANGE_KEY:
        params["access_key"] = EXCHANGE_KEY 

    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(EXCHANGE_CONVERT_URL, params=params)
        r.raise_for_status()
        data = r.json()
        # We make an asynchronous GET request to the exchangerate.host API with the specified parameters. We set a timeout of 10 seconds to avoid hanging indefinitely if the API is slow or unresponsive. After getting the response, we check for HTTP errors and parse the JSON data.

    # Typical response includes "result" and "info" fields [page:2]
    if not data.get("success", True) and "error" in data:
        raise ValueError(data["error"].get("info", "Conversion failed"))

    return {
        "result": data.get("result"),
        "rate": (data.get("info") or {}).get("quote"),
    }


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    # We get the text of the incoming message, ensuring it's a string and stripping any leading/trailing whitespace. If the text is empty after stripping, we return early since there's nothing to process.

    if not text:
        return

    parts = text.split()
    amount = None
    # We check if the last part of the message can be parsed as a number, which would indicate that the user is trying to convert a specific amount. If parsing fails, we treat the entire message as the country name.

    if len(parts) >= 2:
        try:
            amount = float(parts[-1].replace(",", "."))
            country = " ".join(parts[:-1])
            # We attempt to parse the last part of the message as a float, allowing for both dot and comma as decimal separators. If this succeeds, we treat the preceding parts as the country name. If it fails (e.g., because the last part isn't a number), we catch the ValueError and treat the entire message as the country name.
        
        except ValueError:
            country = text
            # If the last part isn't a valid number, we assume the user just sent a country name without an amount, so we set the country to the entire text and leave amount as None.

    else:
        country = text
        # If there's only one part, we treat it as the country name and leave amount as None.

    try:
        info = await country_info(country)
        # We call the country_info function to get the country's details (name, capital, currency code, and currency name). This function makes an API call to REST Countries. If the country isn't found or there's an error, it will raise an exception that we catch below.

    except httpx.HTTPStatusError:
        await update.message.reply_text("I couldn't find that country. Try a different spelling.")
        return
        # If the REST Countries API returns a non-200 status code (e.g., 404 for not found), we catch the HTTPStatusError and inform the user that the country couldn't be found, suggesting they try a different spelling. We then return early since we can't proceed without valid country information.

    except Exception:
        await update.message.reply_text("Something went wrong looking up the country.")
        return
        # If any other exception occurs (e.g., network issues, unexpected response format), we catch it and inform the user that something went wrong while looking up the country. We then return early since we can't proceed without valid country information.

    if amount is None:
        amount = 1.0
        # If the user didn't specify an amount, we default to converting 1 unit of the country's currency to USD. This allows us to show the exchange rate even when no specific amount is given.
    try:
        conv = await convert_to_usd(info["currency_code"], amount)
        # We call the convert_to_usd function to convert the specified amount of the country's currency to USD. This function makes an API call to exchangerate.host. If there's an error (e.g., invalid currency code, API issues), it will raise an exception that we catch below.


    except Exception:
        # Still show capital/currency even if conversion API fails
        await update.message.reply_text(
            f"Country: {info['name']}\n"
            f"Capital: {info['capital']}\n"
            f"Currency: {info['currency_name']} ({info['currency_code']})\n"
            f"USD conversion: unavailable right now."
        )
        return
        # If any exception occurs during the currency conversion (e.g., invalid currency code, API issues), we catch it and inform the user that USD conversion is unavailable. However, we still show the country name, capital, and currency information since we were able to retrieve that successfully. We then return early since we can't provide the conversion result.

    # Format reply
    result = conv["result"]
    # The "result" field contains the converted amount in USD. The "rate" (or "quote") field contains the exchange rate used for the conversion, which we can use to show the rate if the user didn't specify an amount.


    rate = conv["rate"]


    if rate is not None and amount == 1.0:
        usd_line = f"1 {info['currency_code']} ≈ {rate:.6f} USD"
    # If the user didn't specify an amount (i.e., amount == 1.0), we can show the exchange rate directly. Otherwise, we show the converted amount. We format the output to be user-friendly, showing the country information and either the exchange rate or the converted amount depending on whether an amount was specified.

    else:
        usd_line = f"{amount:g} {info['currency_code']} ≈ {result:.2f} USD"
    # If the user specified an amount, we show the converted amount in USD. We format it to 6 decimal places for readability.

    await update.message.reply_text(
        f"Country: {info['name']}\n"
        f"Capital: {info['capital']}\n"
        f"Currency: {info['currency_name']} ({info['currency_code']})\n"
        f"{usd_line}"
    )
    # Finally, we send a reply to the user with the country name, capital, currency information, and either the exchange rate or the converted amount in USD, depending on whether the user specified an amount or not. We format the numbers for readability.

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.run_polling()
# The main function sets up the Telegram bot application, registers the command and message handlers, and starts polling for updates. The CommandHandler listens for the "/start" command and routes it to the start function, while the MessageHandler listens for any text messages that are not commands and routes them to the handle_message function.


if __name__ == "__main__":
    main()
# This checks if the script is being run directly (as the main module) and calls the main function to start the bot.
