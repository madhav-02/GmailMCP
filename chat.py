"""
Terminal chat with Gemini + your Gmail MCP server (step 6).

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
- Before sending, show the user the recipient, subject and body you plan to use.
- Keep answers short and plain text (no markdown tables); this is a terminal."""

# Tools the chat client refuses to run for now. send_email gets a proper
# y/n confirmation in step 7; until then it's simply blocked.
BLOCKED_TOOLS = {"send_email"}


def mcp_tool_to_gemini(tool) -> types.FunctionDeclaration:
    """Translate one MCP tool description into Gemini's format.
    Both use JSON Schema for the inputs, so this is mostly copying fields."""
    return types.FunctionDeclaration(
        name=tool.name,
        description=tool.description or "",
        parameters_json_schema=tool.input_schema,
    )


async def run_tool(session: ClientSession, name: str, args: dict) -> dict:
    """Run one tool on the MCP server and package the result for Gemini."""
    if name in BLOCKED_TOOLS:
        return {"error": f"{name} is disabled in this client for now. Offer to create a draft instead."}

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


async def answer(chat, session: ClientSession, user_text: str) -> str:
    """Send one user message and keep running tools until Gemini replies in text."""
    response = await send(chat, user_text)

    for _ in range(MAX_TOOL_ROUNDS):
        calls = response.function_calls
        if not calls:
            return response.text or "(no answer)"

        # Gemini may ask for several tools at once: run them all, reply with all results.
        replies = []
        for call in calls:
            output = await run_tool(session, call.name, dict(call.args or {}))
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
                    reply = await answer(chat, session, user_text)
                except errors.APIError as e:
                    if e.code == 429:
                        reply = "(Gemini free-tier limit reached. Wait a minute and try again.)"
                    elif e.code in RETRY_CODES:
                        reply = (f"(Gemini model {MODEL} is overloaded right now. Try again later, "
                                 "or set GEMINI_MODEL=gemini-2.5-flash in .env and restart.)")
                    else:
                        reply = f"(Gemini error {e.code}: {e.message})"
                print(f"\ngemini> {reply}\n")

    print("Bye!")


if __name__ == "__main__":
    asyncio.run(main())
