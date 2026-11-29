"""
In-chat commands:
    /phone <number>   switch to another customer (separate session and cart)
    /reset            forget this customer's conversation
    /quit             exit
"""

import argparse
import json

import agent
import tools

DIM, CYAN, RESET = "\033[2m", "\033[36m", "\033[0m"


def print_trace(name: str, args: dict, result) -> None:
    shown = json.dumps(result, ensure_ascii=False)
    if len(shown) > 160:
        shown = shown[:157] + "..."
    print(f"{DIM}  🔧 {name}({json.dumps(args, ensure_ascii=False)}) -> {shown}{RESET}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the store agent in the terminal.")
    parser.add_argument("--phone", default="201000000001", help="simulated customer phone number")
    parser.add_argument("--quiet", action="store_true", help="hide tool-call trace")
    args = parser.parse_args()

    if not args.quiet:
        tools.set_trace_hook(print_trace)

    phone = args.phone
    print(f"Simulating customer {phone}. Type /quit to exit, /phone <n>, /reset.\n")
    while True:
        try:
            text = input(f"{CYAN}[{phone}] You > {RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/reset":
            agent.reset_session(phone)
            print("Session reset.\n")
            continue
        if text.startswith("/phone "):
            phone = text.split(maxsplit=1)[1].strip()
            print(f"Now chatting as {phone}.\n")
            continue
        try:
            print(f"Bot > {agent.chat_with_agent(phone, text)}\n")
        except RuntimeError as exc:
            print(f"Error: {exc}")
            break


if __name__ == "__main__":
    main()
