"""
Gmail login helper (step 3).

What it does:
  - The first time, it opens your browser so you can sign in to Google and
    allow access. Google then gives back a token, which is saved to token.json.
  - After that, it reuses token.json and refreshes it automatically,
    so you don't have to sign in again (until the token expires).

Run it once by hand to sign in:
    python gmail_auth.py
"""

from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Files live next to this script, so it works no matter which folder you run it from.
PROJECT_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = PROJECT_DIR / "credentials.json"  # from Google Cloud (step 2)
TOKEN_FILE = PROJECT_DIR / "token.json"              # created by this script

# "Scopes" = which permissions we ask Google for.
# gmail.modify lets us read, search, label, draft and send.
# It can NOT permanently delete email, which is a nice safety limit.
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


class NotLoggedInError(Exception):
    """Raised when there is no usable token and we aren't allowed to open a browser."""


def get_credentials(interactive: bool = True) -> Credentials:
    """Return valid Google credentials.

    interactive=True  -> may open the browser to sign in (use when running by hand).
    interactive=False -> never opens a browser; raises NotLoggedInError instead.
                         The MCP server uses this, because it runs in the background.
    """
    creds = None

    # 1. Try the saved token.
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    # 2. Token is fine: done.
    if creds and creds.valid:
        return creds

    # 3. Token expired but can be refreshed silently.
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json())
            return creds
        except RefreshError:
            # Common in Google "Testing" mode: logins expire after 7 days.
            creds = None

    # 4. Need a fresh sign-in in the browser.
    if not interactive:
        raise NotLoggedInError(
            "Not signed in to Gmail (or the login expired). "
            "Run `python gmail_auth.py` in the GmailMCP folder to sign in again."
        )

    if not CREDENTIALS_FILE.exists():
        raise FileNotFoundError(
            f"Missing {CREDENTIALS_FILE}. Download it from Google Cloud (see docs/step2)."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
    # Starts a tiny web server on your computer to receive Google's answer,
    # and opens your browser to the Google sign-in page.
    creds = flow.run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())
    return creds


def get_gmail_service(interactive: bool = True):
    """Return a ready-to-use Gmail API client."""
    creds = get_credentials(interactive=interactive)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


if __name__ == "__main__":
    # Manual test: sign in, then show which account we're connected to.
    service = get_gmail_service(interactive=True)
    profile = service.users().getProfile(userId="me").execute()
    print("Signed in to Gmail as:", profile["emailAddress"])
    print("Total messages in mailbox:", profile["messagesTotal"])
    print(f"Token saved to {TOKEN_FILE}")
