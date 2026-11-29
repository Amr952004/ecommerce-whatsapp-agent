import contextvars
import functools
import os
import re
from typing import Any, Callable, Dict, List, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
REQUEST_TIMEOUT = 10  # seconds

# --------------------------------------------------------------------------- #
# Internal helpers (underscore-prefixed, never exposed to the model)
# --------------------------------------------------------------------------- #

_current_customer: contextvars.ContextVar = contextvars.ContextVar(
    "current_customer", default=None
)
_trace_hook: Optional[Callable[[str, Dict[str, Any], Any], None]] = None


def set_current_customer(customer_id: str) -> contextvars.Token:
    """Bind the WhatsApp ID of the customer being served (used by agent.py)."""
    return _current_customer.set(customer_id)


def reset_current_customer(token: contextvars.Token) -> None:
    """Undo ``set_current_customer``."""
    _current_customer.reset(token)


def set_trace_hook(hook: Optional[Callable[[str, Dict[str, Any], Any], None]]) -> None:
    """Register a callback ``hook(tool_name, arguments, result)`` (used by the simulator)."""
    global _trace_hook
    _trace_hook = hook


def _traced(fn: Callable) -> Callable:
    """Report every tool call to the trace hook while keeping the signature intact."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if _trace_hook:
            try:
                _trace_hook(fn.__name__, kwargs or {"args": args}, result)
            except Exception:  # tracing must never break a tool call
                pass
        return result

    return wrapper


def _customer(customer_name: str) -> str:
    """Return the bound customer ID if set, otherwise the supplied value."""
    return _current_customer.get() or (customer_name or "").strip()


def _call(method: str, path: str, **kwargs) -> Dict[str, Any]:
    """Call the backend. Returns ``{"data": ...}`` or ``{"error": ...}``."""
    try:
        resp = requests.request(
            method, f"{BACKEND_URL}{path}", timeout=REQUEST_TIMEOUT, **kwargs
        )
    except requests.RequestException as exc:
        return {"error": f"Store backend is unreachable ({exc.__class__.__name__})."}
    try:
        body = resp.json()
    except ValueError:
        body = None
    if resp.status_code >= 400:
        detail = body.get("detail") if isinstance(body, dict) else None
        return {"error": str(detail or f"Backend returned HTTP {resp.status_code}.")}
    return {"data": body}


def _owns(order: Dict[str, Any]) -> bool:
    """True if the order belongs to the bound customer (or no customer is bound)."""
    bound = _current_customer.get()
    return bound is None or order.get("customer_name") == bound


# --------------------------------------------------------------------------- #
# Tool 01 - 03: catalogue
# --------------------------------------------------------------------------- #


@_traced
def list_categories() -> Dict[str, Any]:
    """List every product category the store sells.

    Use this when the customer asks what the store offers or wants to browse.

    Returns:
        A dict with a "categories" list; each item has id, name and description.
    """
    res = _call("GET", "/categories")
    if "error" in res:
        return res
    return {"categories": res["data"]}


@_traced
def search_products(
    keyword: str = "", category_id: int = 0, in_stock_only: bool = False
) -> Dict[str, Any]:
    """Search products by name keyword and/or category, with live price and stock.

    Product names are in English, so translate Arabic keywords to English first
    (for example "كيبورد" becomes "Keyboard"). Use one product per call.

    Args:
        keyword: Part of the product name, e.g. "Mouse". Empty means any product.
        category_id: Category id to filter by. Use 0 for all categories.
        in_stock_only: If True, hide products whose stock is 0.

    Returns:
        A dict with "count" and "products"; each product has id, name,
        description, price, stock and category_id.
    """
    params: Dict[str, Any] = {"in_stock_only": in_stock_only, "limit": 100}
    if category_id:
        params["category_id"] = category_id

    def fetch(term: str) -> Dict[str, Any]:
        p = dict(params)
        if term:
            p["search"] = term
        return _call("GET", "/products", params=p)

    res = fetch(keyword.strip())
    if "error" in res:
        return res
    products: List[Dict[str, Any]] = res["data"]
    fuzzy = False

    # Fallback: a multi-word keyword that matched nothing is retried word by word.
    if not products and keyword.strip():
        found: Dict[int, Dict[str, Any]] = {}
        for token in re.findall(r"\w+", keyword):
            if len(token) < 3:
                continue
            sub = fetch(token)
            if "data" in sub:
                for prod in sub["data"]:
                    found[prod["id"]] = prod
        products = list(found.values())
        fuzzy = bool(products)

    result: Dict[str, Any] = {"count": len(products), "products": products}
    if fuzzy:
        result["note"] = "No exact match; these are partial matches. Confirm with the customer."
    return result


@_traced
def get_product_details(product_id: int) -> Dict[str, Any]:
    """Get the full details, price and remaining stock of one product.

    Args:
        product_id: The numeric product id (from search_products).

    Returns:
        A dict with id, name, description, price, stock and category_id.
    """
    res = _call("GET", f"/products/{int(product_id)}")
    return res if "error" in res else res["data"]


# --------------------------------------------------------------------------- #
# Tool 04 - 07: cart
# --------------------------------------------------------------------------- #


@_traced
def get_customer_cart(customer_name: str) -> Dict[str, Any]:
    """Show the items currently in a customer's cart and the running total.

    Args:
        customer_name: The customer's WhatsApp ID (phone number) from the system prompt.

    Returns:
        A dict with items (id, product_name, unit_price, quantity, subtotal),
        total_items and total_price.
    """
    res = _call("GET", f"/cart/{_customer(customer_name)}")
    return res if "error" in res else res["data"]


@_traced
def add_item_to_cart(
    customer_name: str, product_id: int, quantity: int = 1
) -> Dict[str, Any]:
    """Add a quantity of a product to the customer's cart (stock is verified).

    Args:
        customer_name: The customer's WhatsApp ID (phone number) from the system prompt.
        product_id: The numeric product id (from search_products).
        quantity: How many units to add. Defaults to 1.

    Returns:
        The cart line (id, product_name, unit_price, quantity, subtotal), or an
        error such as "Not enough stock available".
    """
    if quantity < 1:
        return {"error": "Quantity must be at least 1."}
    res = _call(
        "POST",
        "/cart/items",
        json={
            "customer_name": _customer(customer_name),
            "product_id": int(product_id),
            "quantity": int(quantity),
        },
    )
    return res if "error" in res else res["data"]


@_traced
def remove_cart_item(item_id: int) -> Dict[str, Any]:
    """Remove one line from the cart using the cart line id.

    The id is the "id" field of an item returned by get_customer_cart (it is
    NOT the product id). Call get_customer_cart first if you do not know it.

    Args:
        item_id: The cart line id.

    Returns:
        A confirmation message, or an error if the line does not exist.
    """
    bound = _current_customer.get()
    if bound is not None:  # make sure the line belongs to this customer
        cart = _call("GET", f"/cart/{bound}")
        if "error" in cart:
            return cart
        if int(item_id) not in {i["id"] for i in cart["data"]["items"]}:
            return {"error": "Cart item not found in your cart."}
    res = _call("DELETE", f"/cart/items/{int(item_id)}")
    return res if "error" in res else res["data"]


@_traced
def clear_customer_cart(customer_name: str) -> Dict[str, Any]:
    """Remove every item from the customer's cart so they can start over.

    Args:
        customer_name: The customer's WhatsApp ID (phone number) from the system prompt.

    Returns:
        A confirmation message.
    """
    res = _call("DELETE", f"/cart/{_customer(customer_name)}")
    return res if "error" in res else res["data"]


# --------------------------------------------------------------------------- #
# Tool 08 - 10: orders
# --------------------------------------------------------------------------- #


@_traced
def checkout_cart(customer_name: str, shipping_address: str) -> Dict[str, Any]:
    """Place the order for everything in the cart: confirms it and deducts real stock.

    Only call this once the customer has clearly asked to check out AND has
    given a shipping address. Never invent an address.

    Args:
        customer_name: The customer's WhatsApp ID (phone number) from the system prompt.
        shipping_address: Delivery address exactly as the customer wrote it.

    Returns:
        The created order: id, items, total_price, status and shipping_address.
        An error is returned if the cart is empty or stock ran out.
    """
    address = (shipping_address or "").strip()
    if not address:
        return {"error": "A shipping address is required to check out."}
    cid = _customer(customer_name)
    res = _call(
        "POST",
        "/orders/checkout",
        json={
            "customer_name": cid,
            "customer_phone": cid if re.fullmatch(r"\+?\d{6,15}", cid) else None,
            "shipping_address": address,
        },
    )
    return res if "error" in res else res["data"]


@_traced
def track_order(order_id: int) -> Dict[str, Any]:
    """Look up the status, items and total of an order by its number.

    Args:
        order_id: The order number (the digits after "#").

    Returns:
        The order: id, status, items, total_price and shipping_address.
    """
    res = _call("GET", f"/orders/{int(order_id)}")
    if "error" in res:
        return res
    if not _owns(res["data"]):
        return {"error": "Order not found."}
    return res["data"]


@_traced
def cancel_order(order_id: int) -> Dict[str, Any]:
    """Cancel an active order and return its items to stock.

    Orders that are already cancelled, shipped or delivered cannot be cancelled.

    Args:
        order_id: The order number (the digits after "#").

    Returns:
        The updated order with status "cancelled", or an error explaining why not.
    """
    current = _call("GET", f"/orders/{int(order_id)}")
    if "error" in current:
        return current
    if not _owns(current["data"]):
        return {"error": "Order not found."}
    if current["data"]["status"].lower() in ("cancelled", "shipped", "delivered"):
        return {
            "error": f"Order #{order_id} is already '{current['data']['status']}' and cannot be cancelled."
        }
    res = _call("PUT", f"/orders/{int(order_id)}/cancel")
    return res if "error" in res else res["data"]


# The exact list handed to Gemini (see agent.py).
ALL_TOOLS: List[Callable] = [
    list_categories,
    search_products,
    get_product_details,
    get_customer_cart,
    add_item_to_cart,
    remove_cart_item,
    clear_customer_cart,
    checkout_cart,
    track_order,
    cancel_order,
]
