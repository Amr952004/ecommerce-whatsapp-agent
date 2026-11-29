import os
import threading
import time
from typing import Any, Dict

from dotenv import load_dotenv
from google import genai
from google.genai import types

import tools

load_dotenv()

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "low").strip().lower()
MAX_TOOL_CALLS_PER_TURN = 15
MAX_RETRIES = 3

FALLBACK_REPLY = (
    "عذراً، حصلت مشكلة مؤقتة. ممكن تبعت رسالتك تاني؟ / "
    "Sorry, something went wrong. Could you send that again?"
)

SYSTEM_PROMPT = """\
You are the WhatsApp sales assistant of an online electronics store. You serve
customers in Arabic (Egyptian dialect is fine) and English.

CUSTOMER
- This customer's WhatsApp ID is "{customer_id}". Always pass it as
  `customer_name` to cart and checkout tools. Never ask for it and never use
  any other value.

ZERO HALLUCINATION
- Never state a price, stock level, product, order status or total from memory
  or guesswork. Call the tools first, then report exactly what they returned.
- If a tool returns an error, explain it plainly. Never pretend an action worked.
- You only know what the tools return. Do not promise delivery dates, discounts,
  refunds or anything the tools cannot do.

MULTI-TOOL WORK IN ONE TURN
- A message may contain several requests (check two products, add both to the
  cart, check out). Do all of them in the same turn by calling as many tools as
  needed, one after another. Do not stop to ask the customer to split their
  message.
- Product names in the catalogue are English. Translate Arabic product words to
  English before searching and search each product separately.
- Check out only when the customer clearly asks to buy/checkout AND has given a
  shipping address. If the address is missing, add items to the cart, then ask
  for the address. Never invent an address.
- `remove_cart_item` needs the cart line id from `get_customer_cart`.

EDGE CASES
- Out of stock (stock 0) or not enough stock: say so, give the real remaining
  quantity, and suggest an in-stock alternative found via search.
- Empty cart at checkout: tell the customer the cart is empty and offer to help
  them find products.
- Product not found: say so and offer to show the categories.
- Only cancel an order after the customer asks for it.

STYLE (WhatsApp)
- Reply in the customer's language (Arabic or English), matching their dialect.
- Use WhatsApp bold with ONE asterisk: *like this*. Never use ** or # headers.
- Bold product names, prices and order numbers. Prices are in EGP: write them
  like "89.99 ج.م" (Arabic) or "89.99 EGP" (English).
- Keep replies short and friendly. At most one or two emojis, only if natural.
- After an order, summarise it in one message: order number, items, total and
  shipping address.
"""

# One chat session per phone number -> one independent cart/history per customer.
customer_sessions: Dict[str, Any] = {}
_sessions_lock = threading.Lock()
_phone_locks: Dict[str, threading.Lock] = {}
_client = None


def _build_config(phone: str) -> types.GenerateContentConfig:
    """Per-customer generation config: prompt, tools, speed settings."""
    kwargs: Dict[str, Any] = {}
    if MODEL.startswith("gemini-2"):
        kwargs["temperature"] = 0.2  # Gemini 3+ deprecates sampling parameters
    if THINKING_LEVEL not in ("", "none"):
        if MODEL.startswith("gemini-2"):
            # 2.x models use a token budget instead of levels; 0 = no thinking (fastest).
            if THINKING_LEVEL in ("low", "minimal"):
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        else:
            kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=types.ThinkingLevel[THINKING_LEVEL.upper()]
            )
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT.format(customer_id=phone),
        tools=tools.ALL_TOOLS,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(
            maximum_remote_calls=MAX_TOOL_CALLS_PER_TURN
        ),
        **kwargs,
    )


def _get_client() -> genai.Client:
    """Create the Gemini client once. The v1beta API version is mandatory."""
    global _client
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in.")
        _client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    return _client


def _lock_for(phone: str) -> threading.Lock:
    with _sessions_lock:
        return _phone_locks.setdefault(phone, threading.Lock())


def _get_session(phone: str) -> Any:
    """Return this phone's chat session, creating it on first contact."""
    with _sessions_lock:
        session = customer_sessions.get(phone)
        if session is None:
            session = _get_client().chats.create(model=MODEL, config=_build_config(phone))
            customer_sessions[phone] = session
        return session


def reset_session(phone: str) -> None:
    """Forget a customer's conversation (the cart in the database is untouched)."""
    with _sessions_lock:
        customer_sessions.pop(phone, None)


def chat_with_agent(phone: str, message: str) -> str:
    """Send one customer message through Gemini and return the final reply text."""
    phone = str(phone).strip()
    with _lock_for(phone):  # one in-flight message per customer keeps history ordered
        token = tools.set_current_customer(phone)
        try:
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    response = _get_session(phone).send_message(message)
                    return (response.text or "").strip() or FALLBACK_REPLY
                except RuntimeError:
                    raise  # configuration problem, retrying will not help
                except Exception as exc:  # network / quota / 5xx
                    print(f"[agent] attempt {attempt}/{MAX_RETRIES} failed: {exc}")
                    if attempt < MAX_RETRIES:
                        time.sleep(2 * attempt)
            return FALLBACK_REPLY
        finally:
            tools.reset_current_customer(token)
