"""
Gmail MCP server (step 4: read tools).

An MCP server is a program that offers "tools" to an AI app. This one offers
Gmail tools. It talks over stdio (standard input/output): the chat client
starts this file as a child process and sends it JSON messages.

IMPORTANT: because stdout is the communication channel, this file must never
print() anything. Use the `log` function below, which writes to stderr.

You normally don't run this file yourself; the chat client starts it.
To check it starts, run:  python server.py   (it then waits silently; Ctrl+C to quit)
"""

import base64
import html
import re
import sys

from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from gmail_auth import NotLoggedInError, get_gmail_service

mcp = MCPServer(
    name="gmail",
    instructions="Tools for searching and reading the user's Gmail.",
)

# Long emails would eat up Claude's context, so we cut bodies at this length.
MAX_BODY_CHARS = 8000

_service = None


def log(*args):
    """Print to stderr (safe), never stdout (that would break the MCP protocol)."""
    print(*args, file=sys.stderr)


def gmail():
    """Create the Gmail client on first use, then reuse it."""
    global _service
    if _service is None:
        # interactive=False: the server must never try to open a browser.
        try:
            _service = get_gmail_service(interactive=False)
        except (NotLoggedInError, FileNotFoundError) as e:
            # ToolError = an error message Claude is allowed to see and explain.
            raise ToolError(str(e)) from e
    return _service


def run(request):
    """Send a Gmail API request, turning Google's errors into readable ToolErrors.
    (Other unexpected crashes are hidden from Claude and only logged on the server.)"""
    try:
        return request.execute()
    except HttpError as e:
        raise ToolError(f"Gmail API error {e.status_code}: {e.reason}") from e


# ---------- Helpers that turn Gmail's raw JSON into readable text ----------

def _header(message: dict, name: str) -> str:
    """Get one header (From, To, Subject, Date...) from a Gmail message."""
    for h in message.get("payload", {}).get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _decode(data: str) -> str:
    """Gmail sends bodies as URL-safe base64. Turn that back into text."""
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")


def _html_to_text(raw_html: str) -> str:
    """Very simple HTML-to-text: drop styles/scripts and tags, keep the words."""
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", raw_html)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _body_text(payload: dict) -> str:
    """Find the email's text. Emails are trees of 'parts'; we prefer plain text,
    and fall back to HTML converted to text."""
    plain, rich = [], []

    def walk(part):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(_html_to_text(_decode(data)))
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    text = "\n".join(plain) if plain else "\n".join(rich)
    return text.strip() or "(no text body)"


def _truncate(text: str, limit: int = MAX_BODY_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[...cut: {len(text) - limit} more characters not shown]"


def _summary_line(message: dict) -> str:
    """One short block per email, used in search results."""
    return (
        f"id: {message['id']}  (thread: {message['threadId']})\n"
        f"  From: {_header(message, 'From')}\n"
        f"  Subject: {_header(message, 'Subject') or '(no subject)'}\n"
        f"  Date: {_header(message, 'Date')}\n"
        f"  Labels: {', '.join(message.get('labelIds', []))}\n"
        f"  Preview: {html.unescape(message.get('snippet', ''))}"
    )


# ---------- The tools ----------
# Each @mcp.tool() function becomes a tool Claude can call. The docstring is the
# description Claude reads, and the type hints become the tool's input schema.

READ_ONLY = ToolAnnotations(readOnlyHint=True)


@mcp.tool(annotations=READ_ONLY)
def search_emails(query: str, max_results: int = 10) -> str:
    """Search the user's Gmail. `query` uses Gmail search syntax, exactly like the
    Gmail search box, e.g. 'from:amazon newer_than:7d', 'is:unread',
    'subject:invoice has:attachment'. Returns id, sender, subject, date and a short
    preview for each match. Use read_email or get_thread with an id for full text."""
    max_results = max(1, min(max_results, 50))
    result = run(gmail().users().messages().list(userId="me", q=query, maxResults=max_results))
    ids = [m["id"] for m in result.get("messages", [])]
    if not ids:
        return f"No emails found for query: {query!r}"

    blocks = []
    for msg_id in ids:
        msg = run(gmail().users().messages().get(
            userId="me", id=msg_id, format="metadata",
            metadataHeaders=["From", "Subject", "Date"],
        ))
        blocks.append(_summary_line(msg))
    return f"Found {len(blocks)} email(s):\n\n" + "\n\n".join(blocks)


@mcp.tool(annotations=READ_ONLY)
def read_email(message_id: str) -> str:
    """Read one email in full (headers and body text) by its message id."""
    msg = run(gmail().users().messages().get(userId="me", id=message_id, format="full"))
    return (
        f"From: {_header(msg, 'From')}\n"
        f"To: {_header(msg, 'To')}\n"
        f"Cc: {_header(msg, 'Cc')}\n"
        f"Date: {_header(msg, 'Date')}\n"
        f"Subject: {_header(msg, 'Subject')}\n"
        f"Message-ID: {_header(msg, 'Message-ID')}\n"
        f"Thread id: {msg['threadId']}\n"
        f"Labels: {', '.join(msg.get('labelIds', []))}\n"
        f"\n{_truncate(_body_text(msg['payload']))}"
    )


@mcp.tool(annotations=READ_ONLY)
def get_thread(thread_id: str) -> str:
    """Get a whole email conversation (thread), oldest message first, formatted
    for summarizing. Each message's body is shortened so long threads still fit."""
    thread = run(gmail().users().threads().get(userId="me", id=thread_id, format="full"))
    messages = thread.get("messages", [])
    per_message_limit = max(1500, MAX_BODY_CHARS * 2 // max(len(messages), 1))

    parts = [f"Thread {thread_id}: {len(messages)} message(s). "
             f"Subject: {_header(messages[0], 'Subject') if messages else ''}"]
    for i, msg in enumerate(messages, start=1):
        parts.append(
            f"--- Message {i} of {len(messages)} (id: {msg['id']}) ---\n"
            f"From: {_header(msg, 'From')}\n"
            f"Date: {_header(msg, 'Date')}\n\n"
            f"{_truncate(_body_text(msg['payload']), per_message_limit)}"
        )
    return "\n\n".join(parts)


if __name__ == "__main__":
    log("Gmail MCP server starting (stdio). Waiting for a client...")
    mcp.run()  # default transport is stdio
