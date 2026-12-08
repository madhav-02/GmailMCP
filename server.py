"""
Gmail MCP server (steps 4-5: read tools + write tools).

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
from email.message import EmailMessage
import re
import sys

from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from gmail_auth import NotLoggedInError, get_gmail_service

mcp = MCPServer(
    name="gmail",
    instructions=(
        "Tools for searching, reading, drafting, sending and labelling the user's Gmail. "
        "Prefer create_draft unless the user clearly asks to send."
    ),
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


# ---------- Write tools (step 5) ----------

def _build_raw_email(to: str, subject: str, body: str, cc: str = "",
                     reply_to_message_id: str = "") -> tuple[str, str | None]:
    """Build an email and encode it the way Gmail wants (base64url).
    Returns (raw, thread_id). If replying, we copy the original's headers so
    Gmail puts the reply in the same conversation."""
    msg = EmailMessage()
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    thread_id = None

    if reply_to_message_id:
        original = run(gmail().users().messages().get(
            userId="me", id=reply_to_message_id, format="metadata",
            metadataHeaders=["Subject", "Message-ID", "References"],
        ))
        thread_id = original["threadId"]
        orig_id = _header(original, "Message-ID")
        if orig_id:
            msg["In-Reply-To"] = orig_id
            msg["References"] = (_header(original, "References") + " " + orig_id).strip()
        if not subject:
            orig_subject = _header(original, "Subject")
            subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject}"

    msg["Subject"] = subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    return raw, thread_id


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
def create_draft(to: str, subject: str, body: str, cc: str = "",
                 reply_to_message_id: str = "") -> str:
    """Save an email as a draft in Gmail (it is NOT sent). The user can review
    and send it from Gmail. `to` and `cc` are comma-separated addresses.
    To draft a reply, pass the original email's id as reply_to_message_id
    (subject may then be left empty to reuse 'Re: <original subject>')."""
    raw, thread_id = _build_raw_email(to, subject, body, cc, reply_to_message_id)
    message = {"raw": raw}
    if thread_id:
        message["threadId"] = thread_id
    draft = run(gmail().users().drafts().create(userId="me", body={"message": message}))
    return f"Draft saved (draft id: {draft['id']}). It has not been sent."


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def send_email(to: str, subject: str, body: str, cc: str = "",
               reply_to_message_id: str = "") -> str:
    """Send an email immediately from the user's Gmail. This cannot be undone.
    Only use when the user has clearly asked to send. `to` and `cc` are
    comma-separated addresses. To reply in an existing conversation, pass the
    original email's id as reply_to_message_id."""
    raw, thread_id = _build_raw_email(to, subject, body, cc, reply_to_message_id)
    message = {"raw": raw}
    if thread_id:
        message["threadId"] = thread_id
    sent = run(gmail().users().messages().send(userId="me", body=message))
    return f"Email sent to {to} (message id: {sent['id']})."


# Gmail's built-in labels. Users type them in many ways, so we normalise.
SYSTEM_LABELS = {"INBOX", "STARRED", "IMPORTANT", "UNREAD", "SPAM", "TRASH",
                 "CATEGORY_PERSONAL", "CATEGORY_SOCIAL", "CATEGORY_PROMOTIONS",
                 "CATEGORY_UPDATES", "CATEGORY_FORUMS"}


def _label_id(name: str, create_if_missing: bool) -> str:
    """Turn a label name like 'Receipts' into Gmail's internal label id."""
    if name.upper() in SYSTEM_LABELS:
        return name.upper()
    labels = run(gmail().users().labels().list(userId="me")).get("labels", [])
    for label in labels:
        if label["name"].lower() == name.lower():
            return label["id"]
    if not create_if_missing:
        raise ToolError(f"No label named {name!r}.")
    new = run(gmail().users().labels().create(userId="me", body={"name": name}))
    return new["id"]


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
def add_label(message_id: str, label: str, remove: bool = False) -> str:
    """Add a label to an email (creates the label if it doesn't exist yet).
    Built-in labels work too: STARRED, IMPORTANT, UNREAD, INBOX.
    Set remove=true to take a label off instead. Examples: mark as read =
    remove UNREAD; archive = remove INBOX."""
    label_id = _label_id(label, create_if_missing=not remove)
    change = {"removeLabelIds": [label_id]} if remove else {"addLabelIds": [label_id]}
    run(gmail().users().messages().modify(userId="me", id=message_id, body=change))
    verb = "Removed" if remove else "Added"
    return f"{verb} label {label!r} {'from' if remove else 'on'} message {message_id}."


if __name__ == "__main__":
    log("Gmail MCP server starting (stdio). Waiting for a client...")
    mcp.run()  # default transport is stdio
