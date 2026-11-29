# WhatsApp AI Agent for E-Commerce (Multi-Tool Calling)

An autonomous WhatsApp sales agent. Customers write in Arabic or English; the
agent (Google Gemini) calls real backend tools to search products, manage the
cart, check out, track and cancel orders, and can chain several tools inside
**one** conversation turn.

```
WhatsApp --neonize--> bot.py --> agent.py (Gemini chat per phone) --> tools.py --HTTP--> backend/ (FastAPI + SQLite)
                                                       ^
                                          simulate_chat.py (terminal, no phone needed)
```

## Layout

```
backend/            FastAPI store: main.py, models.py, schemas.py, database.py, seed_data.py, ecommerce.db
tools.py            the 10 typed, documented tools
agent.py            Gemini sessions (one per phone number), system prompt
bot.py              live WhatsApp server (neonize, QR login)
simulate_chat.py    terminal simulator with a tool-call trace
```

## Setup

Requires Python 3.10+ and a Gemini API key (https://aistudio.google.com/apikey).

```bash
python -m venv .venv
source .venv/bin/activate          # Mac/Linux
.venv\Scripts\Activate.ps1         # Windows PowerShell
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

On Windows PowerShell, if activation says "running scripts is disabled", run once:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Edit `.env` (never commit it):

| Variable | Meaning |
|----------|---------|
| `GEMINI_API_KEY` | your key from https://aistudio.google.com/apikey |
| `GEMINI_MODEL` | Gemini model name, e.g. `gemini-3.8-flash` (default) or the faster `gemini-3.5-flash-lite` |
| `GEMINI_THINKING_LEVEL` | `low` (fastest, default), `medium`, `high`, or `none` |
| `BACKEND_URL` | store API address, default `http://127.0.0.1:8000` |

Model availability depends on your Google account. If you get `404 ... no longer available to new users`, list the models your key can use and pick one:

```bash
python -c "from google import genai; import os; from dotenv import load_dotenv; load_dotenv(); c=genai.Client(api_key=os.environ['GEMINI_API_KEY']); [print(m.name) for m in c.models.list() if 'flash' in m.name]"
```

## Run

**1. Backend** (terminal 1). A seeded `ecommerce.db` is included; to reset it, delete the file and run `python seed_data.py`.

```bash
cd backend
python seed_data.py            # only needed for a fresh database
uvicorn main:app --port 8000   # API docs: http://127.0.0.1:8000/docs
```

**2. Simulator** (terminal 2, project root), no WhatsApp needed:

```bash
python simulate_chat.py
python simulate_chat.py --phone 201111111111   # a second customer with a separate cart
```

Try the multi-tool message (every tool call is printed in grey):

> مساء الخير، شوفلي الكيبورد الميكانيكال والماوس الجيمينج متاحين ولا لأ؟ وضيفلي واحد من كل نوع للسلة، وعمل تشيك أوت لعنواني في القاهرة - المعادي.

Commands: `/phone <n>` switch customer, `/reset` clear the conversation, `/quit`.

**3. Live WhatsApp** (terminal 2, project root):

```bash
python bot.py
```

On first run a QR code appears. On the store phone: WhatsApp -> Settings -> Linked Devices -> Link a device -> scan it. The session is saved in `neonize_session.sqlite3` (git-ignored; it holds credentials). Then message that number from another phone.

## Tools (tools.py)

| # | Tool | Backend endpoint |
|---|------|------------------|
| 1 | `list_categories()` | `GET /categories` |
| 2 | `search_products(keyword, category_id, in_stock_only)` | `GET /products` |
| 3 | `get_product_details(product_id)` | `GET /products/{id}` |
| 4 | `get_customer_cart(customer_name)` | `GET /cart/{name}` |
| 5 | `add_item_to_cart(customer_name, product_id, quantity)` | `POST /cart/items` |
| 6 | `remove_cart_item(item_id)` | `DELETE /cart/items/{id}` |
| 7 | `clear_customer_cart(customer_name)` | `DELETE /cart/{name}` |
| 8 | `checkout_cart(customer_name, shipping_address)` | `POST /orders/checkout` |
| 9 | `track_order(order_id)` | `GET /orders/{id}` |
| 10 | `cancel_order(order_id)` | `PUT /orders/{id}/cancel` |

## Design notes

- **Multi-tool in one turn:** Gemini's automatic function calling runs the whole search -> add -> checkout chain inside a single `send_message` call.
- **Zero hallucination:** the system prompt forbids quoting prices/stock/order data not returned by a tool; tool errors (out of stock, empty cart) are passed to the model verbatim.
- **Session isolation:** `customer_sessions[phone]` holds one Gemini chat per customer. In addition, `tools.py` forces the current customer's ID on cart/checkout calls and blocks tracking/cancelling other customers' orders, so a model mistake cannot cross customers.
- **Speed:** `GEMINI_THINKING_LEVEL=low` keeps replies fast; the agent was demonstrated with `gemini-3.5-flash-lite`.
- **Gemini client** is created with `http_options={"api_version": "v1beta"}`.
- **Backend changes to the starter** (all small, all tested):
  - Orders store a `shipping_address` (accepted by checkout, trimmed, returned in order responses). Older `ecommerce.db` files are upgraded automatically at startup by `ensure_schema()` in `database.py`.
  - `PUT /orders/{id}/cancel` rejects orders that are already cancelled, shipped or delivered, so stock is never restored twice.
  - `PATCH /orders/{id}/status` only accepts `pending, confirmed, shipped, delivered, cancelled`, and a cancelled order cannot be reopened (that would skip re-deducting stock).
  - Setting a cart item's quantity to 0 now returns a normal `200` message instead of raising an `HTTPException(200)`.
- Replies use WhatsApp formatting (`*bold*`) and match the customer's language.

## Troubleshooting

- `GEMINI_API_KEY is not set`: create `.env` from `.env.example`.
- `404 ... model ... no longer available`: change `GEMINI_MODEL` (see Setup).
- Cannot type in the terminal: the terminal is busy running `uvicorn`/`bot.py`; open a new one or press Ctrl+C.
- QR code `Login event: timeout`: scan faster (a new code appears every ~20 s), or delete `neonize_session.sqlite3` and rerun `bot.py`.
- To test live WhatsApp you need two numbers: the bot ignores messages sent from its own number.
- "Store backend is unreachable": start `uvicorn` first (or fix `BACKEND_URL`).
- QR code not showing / session expired: delete `neonize_session.sqlite3` and run `bot.py` again.
