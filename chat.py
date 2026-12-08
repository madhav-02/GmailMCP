"""
Terminal chat with Gemini + your Gmail MCP server (steps 6-7).

How it works, in one picture:

    you (terminal)  <->  chat.py (MCP client)  <->  Gemini (the AI, on Google's servers)
                               |
                               +--stdio-->  server.py (MCP server)  <->  Gmail API

1. chat.py starts server.py and asks it which tools it has.
2. It tells Gemini about those tools.
3. When Gemini wants to use a tool, it doesn't run it itself: it replies with a
   "function call" (tool name + arguments). chat.py runs that tool on the MCP
   server and sends the result back to Gemini. Repeat until Gemini answers in text.

Run:  python chat.py      (needs GEMINI_API_KEY in a .env file, see README)
"""

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PROJECT_DIR = Path(__file__).resolve().parent
SERVER_FILE = PROJECT_DIR / "server.py"

load_dotenv(PROJECT_DIR / ".env")  # reads GEMINI_API_KEY (and optional GEMINI_MODEL) from .env
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")

# Safety limit: max tool calls Gemini may chain for one message of yours.
MAX_TOOL_ROUNDS = 10

SYSTEM_PROMPT = """You are a helpful email assistant in a terminal. You can use
Gmail tools to search, read, summarize, draft, label and send the user's email.
- Search first to find message/thread ids, then read what you need.
- Prefer create_draft. Only use send_email when the user clearly asks to send.
- When the user asks to send, just call send_email: this app shows the email
  and asks the user y/n itself. If they decline, don't retry unless asked.
- Keep answers short and plain text (no markdown tables); this is a terminal."""


def needs_confirmation(tool) -> bool:
    """A tool needs your y/n if the MCP server marked it destructiveHint=True
    (can't be undone). In our server that's send_email. Reading the server's
    annotation means a new dangerous tool is protected automatically."""
    return bool(tool.annotations and tool.annotations.destructive_hint)


async def ask_user_to_confirm(name: str, args: dict) -> bool:
    """Show exactly what the tool will do and wait for y/n in the terminal."""
    print(f"\n  ⚠️  Gemini wants to run {name}, which can't be undone:")
    if name == "send_email":
        print(f"     To:      {args.get('to', '')}")
        if args.get("cc"):
            print(f"     Cc:      {args['cc']}")
        print(f"     Subject: {args.get('subject', '') or '(Re: original subject)'}")
        if args.get("reply_to_message_id"):
            print(f"     Reply to message: {args['reply_to_message_id']}")
        print("     Body:")
        for line in str(args.get("body", "")).splitlines() or [""]:
            print(f"       | {line}")
    else:
        for key, value in args.items():
            print(f"     {key}: {value!r}")

    while True:
        choice = (await asyncio.to_thread(input, "  Allow? [y/n]: ")).strip().lower()
        if choice in {"y", "yes"}:
            return True
        if choice in {"n", "no", ""}:
            return False


def mcp_tool_to_gemini(tool) -> types.FunctionDeclaration:
    """Translate one MCP tool description into Gemini's format.
    Both use JSON Schema for the inputs, so this is mostly copying fields."""
    return types.FunctionDeclaration(
        name=tool.name,
        description=tool.description or "",
        parameters_json_schema=tool.input_schema,
    )


async def run_tool(session: ClientSession, tools_by_name: dict, name: str, args: dict) -> dict:
    """Run one tool on the MCP server and package the result for Gemini."""
    tool = tools_by_name.get(name)
    if tool is None:
        return {"error": f"Unknown tool {name!r}."}

    if needs_confirmation(tool) and not await ask_user_to_confirm(name, args):
        print("  [cancelled, nothing was sent]")
        return {"error": "The user declined. The action was NOT performed. "
                         "Ask what they'd like to change, or offer a draft instead."}

    print(f"  [tool] {name}({', '.join(f'{k}={v!r}' for k, v in args.items())})")
    result = await session.call_tool(name, args)
    text = "\n".join(block.text for block in result.content if block.type == "text")
    return {"error": text} if result.is_error else {"result": text}


# Gemini sometimes answers 503 ("high demand") or 500. Those are temporary,
# so we wait and try again: 2s, then 4s, then 8s, before giving up.
RETRY_CODES = {500, 503}
RETRY_DELAYS = [2, 4, 8]


async def send(chat, message):
    """chat.send_message, but with automatic retries on temporary errors."""
    for delay in RETRY_DELAYS:
        try:
            return await chat.send_message(message)
        except errors.APIError as e:
            if e.code not in RETRY_CODES:
                raise
            print(f"  [gemini busy ({e.code}), retrying in {delay}s...]")
            await asyncio.sleep(delay)
    return await chat.send_message(message)  # last try; errors go to the caller


async def answer(chat, session: ClientSession, tools_by_name: dict, user_text: str) -> str:
    """Send one user message and keep running tools until Gemini replies in text."""
    response = await send(chat, user_text)

    for _ in range(MAX_TOOL_ROUNDS):
        calls = response.function_calls
        if not calls:
            return response.text or "(no answer)"

        # Gemini may ask for several tools at once: run them all, reply with all results.
        replies = []
        for call in calls:
            output = await run_tool(session, tools_by_name, call.name, dict(call.args or {}))
            replies.append(types.Part.from_function_response(name=call.name, response=output, id=call.id))
        response = await send(chat, replies)

    return "(Stopped: too many tool calls in a row. Try a more specific question.)"


async def main():
    if not os.getenv("GEMINI_API_KEY"):
        sys.exit("Missing GEMINI_API_KEY. Put it in a .env file in this folder (see README).")

    gemini = genai.Client()  # picks up GEMINI_API_KEY automatically
    server = StdioServerParameters(command=sys.executable, args=[str(SERVER_FILE)])

    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            tools_by_name = {t.name: t for t in mcp_tools}

            chat = gemini.aio.chats.create(
                model=MODEL,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    tools=[types.Tool(function_declarations=[mcp_tool_to_gemini(t) for t in mcp_tools])],
                    # We run tools ourselves (so we can show and later confirm them).
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )

            print(f"Gmail chat ready ({MODEL}). Tools: {', '.join(t.name for t in mcp_tools)}")
            guarded = [t.name for t in mcp_tools if needs_confirmation(t)]
            print(f"Will ask y/n before: {', '.join(guarded) or 'nothing'}")
            print("Type a question, or 'quit' to exit.\n")

            while True:
                try:
                    user_text = (await asyncio.to_thread(input, "you> ")).strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if user_text.lower() in {"quit", "exit", "q"}:
                    break
                if not user_text:
                    continue

                try:
                    reply = await answer(chat, session, tools_by_name, user_text)
                except errors.APIError as e:
                    if e.code == 429:
                        reply = "(Gemini free-tier limit reached. Wait a minute and try again.)"
                    elif e.code in RETRY_CODES:
                        reply = (f"(Gemini model {MODEL} is overloaded right now. Try again later, "
                                 "or set GEMINI_MODEL=gemini-3.5-flash-lite in .env and restart.)")
                    else:
                        reply = f"(Gemini error {e.code}: {e.message})"
                print(f"\ngemini> {reply}\n")

    print("Bye!")


if __name__ == "__main__":
    asyncio.run(main())
