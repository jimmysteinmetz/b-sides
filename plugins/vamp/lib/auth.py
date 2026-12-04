"""Shared auth for Google Calendar.

Google blocks the calendar scope for gcloud's built-in OAuth client, so plain ADC can no longer
read a calendar. `calendar_login()` signs in once through our own OAuth client and saves a
read-only token; `get_calendar_service()` uses that token when present and ADC otherwise.
"""

from __future__ import annotations

import os
from pathlib import Path

from google.auth import default
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
CONFIG_DIR = Path.home() / ".config" / "js-tooling"
CLIENT_FILE = CONFIG_DIR / "oauth-client.json"  # Desktop OAuth client, downloaded from the console
TOKEN_FILE = CONFIG_DIR / "calendar-token.json"  # written by calendar_login()


def calendar_login() -> Path:
    """Sign in through the browser with our own OAuth client and save a read-only token."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), CALENDAR_SCOPES)
    creds = flow.run_local_server(port=0)
    with os.fdopen(os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        fh.write(creds.to_json())
    return TOKEN_FILE


def get_calendar_service():
    """Build a Google Calendar API v3 service from the saved token, or ADC if there is none."""
    if TOKEN_FILE.exists():
        from google.oauth2.credentials import Credentials

        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), CALENDAR_SCOPES)
    else:
        creds, _ = default(scopes=CALENDAR_SCOPES)
    creds.refresh(Request())
    return build("calendar", "v3", credentials=creds)
