# Gmail MCP: chat with your Gmail from the terminal

A small learning project with two parts:

1. **`server.py`, an MCP server.** It gives an AI six Gmail tools.
2. **`chat.py`, a terminal chat client.** It connects Gemini to that server, so you can ask things like *"summarize my unread emails"*.

```
you (terminal)  <->  chat.py (MCP client)  <->  Gemini API
                         |
                         +--stdio-->  server.py (MCP server)  <->  Gmail API
```

## What is MCP?

The **Model Context Protocol** is a standard way for AI apps to use tools.

- An **MCP server** offers tools. Each tool has a name, a description and inputs.
- An **MCP client** connects to a server, lists its tools, and calls them.

Here, the client starts the server as a child process and they talk over **stdio**: JSON messages travel through the server's standard input and output. That's why `server.py` must never `print()`.

The AI itself never touches Gmail. It only *asks* for a tool, and your code runs it. Because the server is a standard MCP server, you could plug it into a different AI or MCP app without changing it.

## Files

| File | What it is |
|---|---|
| `server.py` | The MCP server and its 6 Gmail tools |
| `chat.py` | The terminal chat client (Gemini + MCP), with y/n before sending |
| `gmail_auth.py` | Google sign-in. Run it once to create `token.json` |
| `try_server.py` | Tests the server without any AI |
| `requirements.txt` | Python libraries |
| `.env.example` | Template for your `.env` (Gemini key and model) |
| `docs/step2-google-cloud-setup.md` | Step-by-step Google Cloud setup |
| `credentials.json`, `token.json`, `.env` | **Secrets.** You create them, and git ignores them |

## The tools

| Tool | What it does | Safety |
|---|---|---|
| `search_emails(query, max_results)` | Gmail search syntax, e.g. `is:unread from:amazon newer_than:7d` | read-only |
| `read_email(message_id)` | One email, in full | read-only |
| `get_thread(thread_id)` | A whole conversation, trimmed for summarizing | read-only |
| `create_draft(to, subject, body, cc, reply_to_message_id)` | Saves a draft and does **not** send it | safe |
| `send_email(to, subject, body, cc, reply_to_message_id)` | Sends immediately | **asks you y/n first** |
| `add_label(message_id, label, remove)` | Adds or removes labels. Also handles mark as read (remove `UNREAD`), archive (remove `INBOX`) and star (add `STARRED`) | safe |

The Google permission used is `gmail.modify`. It can read, label, draft and send, but it **cannot permanently delete** email.

## Setup (once)

**Needs Python 3.11 or newer.** Check with `python3 --version`. The Python built into macOS is too old, so install a newer one with `brew install python@3.12` or from python.org.

1. **Google Cloud:** follow `docs/step2-google-cloud-setup.md`. You'll end up with `credentials.json` in this folder.
2. **Python environment:**
   ```
   cd /Users/maddex/CodingProjects/GmailMCP
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Sign in to Gmail:** `python gmail_auth.py`. Your browser opens. On the "Google hasn't verified this app" screen, click **Continue**, which is fine because you're the developer. This creates `token.json`.
4. **Gemini key:** get a free key at aistudio.google.com ("Get API key"). Then:
   ```
   cp .env.example .env
   open -e .env      # paste your key, save
   ```

## Run

```
cd /Users/maddex/CodingProjects/GmailMCP
source .venv/bin/activate
python chat.py
```

Things to try:
- `summarize my 5 latest unread emails`
- `what's the latest thread with <name> about?`
- `draft a reply to the last email from <name> saying I'll call tomorrow`
- `label the newest email from amazon as Receipts and mark it read`
- `send an email to <your address> saying hello` (you'll see a preview and a y/n prompt)

Type `quit` to exit. Each `[tool] ...` line shows a tool call Gemini made.

## Troubleshooting

| Problem | Fix |
|---|---|
| `No matching distribution found for mcp` | Your Python is too old. Use Python 3.11+ and recreate `.venv` |
| `Not signed in to Gmail (or the login expired)` / `invalid_grant` | Run `python gmail_auth.py` again. Apps in Google "Testing" mode have to sign in again every 7 days |
| `Access blocked: app has not completed verification` | Add your Gmail address under Google Auth Platform > Audience > **Test users** |
| Gemini `503` "high demand" | The app retries automatically. If it still fails, set `GEMINI_MODEL=gemini-3.5-flash-lite` in `.env` |
| Gemini `404` model not available | Pick another model in `.env`. The AI Studio website lists the current ones |
| Gemini `429` | You hit the free-tier limit. Wait a minute, or check your limits at aistudio.google.com/rate-limit |
| Model line ignored in `.env` | Make sure the line doesn't start with `#` |

## Privacy notes

- `credentials.json`, `token.json` and `.env` are effectively passwords. `.gitignore` keeps them out of git, so never share them.
- On Gemini's **free tier**, Google may use what you send to improve its products. That includes the email text the tools read. Use the paid tier if that matters to you.
