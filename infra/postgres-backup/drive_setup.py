"""Owner-run desktop helper. No credentials are printed or sent to the agent.

Install google-auth-oauthlib and google-api-python-client locally. Run with
a downloaded Desktop OAuth client JSON. Keep resulting token file private.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from drive_destination import FOLDER_MIME, SCOPE, execute, private_owner_only


def main():
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    parser = argparse.ArgumentParser()
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--owner", required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit("Output exists; choose a new private file.")
    creds = InstalledAppFlow.from_client_secrets_file(str(args.client), [SCOPE]).run_local_server(
        port=0, access_type="offline", prompt="consent",
    )
    if not creds.refresh_token:
        raise SystemExit("Offline authorization was not granted.")
    api = build("drive", "v3", credentials=creds, cache_discovery=False)
    about = execute(api.about().get(fields="user(emailAddress),storageQuota(limit,usage)"))
    if about["user"]["emailAddress"].casefold() != args.owner.casefold():
        raise SystemExit("Different Drive account. No folder created.")
    folder = execute(api.files().create(
        body={"name": "OmniFactory Backups — Food_Porn PostgreSQL", "mimeType": FOLDER_MIME},
        fields="id,ownedByMe,trashed",
    ))
    if not folder.get("ownedByMe") or folder.get("trashed"):
        raise SystemExit("The folder is not owned by the selected account.")
    private_owner_only(api, folder["id"])
    values = {
        "BACKUP_DESTINATION": "drive",
        "BACKUP_DRIVE_OWNER_EMAIL": args.owner,
        "BACKUP_DRIVE_FOLDER_ID": folder["id"],
        "BACKUP_DRIVE_CLIENT_ID": creds.client_id,
        "BACKUP_DRIVE_CLIENT_SECRET": creds.client_secret,
        "BACKUP_DRIVE_REFRESH_TOKEN": creds.refresh_token,
    }
    with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump(values, out, indent=2)
    print("Private variable file created. Transfer values directly into Railway; never send the file in chat.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"SETUP_FAILED {type(exc).__name__}") from None
