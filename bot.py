"""Live WhatsApp bridge using neonize.

First run prints a QR code in the terminal: scan it from WhatsApp on the phone
that will act as the store's number (Settings -> Linked Devices -> Link a
device). The login is stored in ``neonize_session.sqlite3``, so later runs
reconnect without a QR code. Each sender's phone number is the key of their
own isolated Gemini session and their own cart.
"""

import logging
from concurrent.futures import ThreadPoolExecutor

from neonize.client import NewClient
from neonize.events import ConnectedEv, MessageEv, PairStatusEv, event

import agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bot")

client = NewClient("neonize_session.sqlite3")
# Gemini calls take seconds; a pool keeps one slow customer from blocking others.
pool = ThreadPoolExecutor(max_workers=8)


@client.event(ConnectedEv)
def on_connected(_: NewClient, __: ConnectedEv) -> None:
    log.info("Connected to WhatsApp. Waiting for customer messages...")


@client.event(PairStatusEv)
def on_paired(_: NewClient, event_data: PairStatusEv) -> None:
    log.info("Paired successfully as %s", event_data.ID.User)


def _extract_text(message: MessageEv) -> str:
    msg = message.Message
    return (msg.conversation or msg.extendedTextMessage.text or "").strip()


def _handle(wa: NewClient, message: MessageEv) -> None:
    source = message.Info.MessageSource
    phone = source.Sender.User  # the customer's phone number = their session key
    text = _extract_text(message)
    try:
        reply = agent.chat_with_agent(phone, text)
    except Exception:
        log.exception("Agent failed for %s", phone)
        reply = agent.FALLBACK_REPLY
    wa.send_message(source.Chat, reply)
    log.info("Replied to %s", phone)


@client.event(MessageEv)
def on_message(wa: NewClient, message: MessageEv) -> None:
    source = message.Info.MessageSource
    if source.IsFromMe or source.IsGroup:  # ignore our own and group messages
        return
    text = _extract_text(message)
    if not text:  # images, stickers, voice notes, ...
        return
    log.info("Message from %s: %s", source.Sender.User, text)
    pool.submit(_handle, wa, message)


if __name__ == "__main__":
    client.connect()  # shows the QR code on first run
    event.wait()      # keep the process alive
