#!/usr/bin/env python3
"""Ask for the Google sign-in details and save them to .env (root only). Run as root."""
import getpass
import os
import re
import subprocess
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"


def ask(label, pattern, read=input):
    while True:
        value = read(label).strip()
        if re.fullmatch(pattern, value):
            return value
        print("  That doesn't look right, try again.")


print("Redirect URI to add in Google Cloud Console:\n  https://ichos.example.com/auth/google/callback\n")
client = ask("Client ID: ", r"[\w.-]+\.apps\.googleusercontent\.com")
secret = ask("Client secret (hidden): ", r"[\w-]{10,}", getpass.getpass)
email = r"[^\s,@\"'\\]+@[^\s,@\"'\\]+\.[^\s,@\"'\\]+"
emails = ask("Who may sign in (Google emails, comma-separated): ", rf"{email}(\s*,\s*{email})*")
fd = os.open(ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    os.fchmod(fd, 0o600)
    f.write(f"ICHOS_GOOGLE_CLIENT_ID={client}\nICHOS_GOOGLE_CLIENT_SECRET={secret}\n"
            f"ICHOS_ALLOWED_EMAILS={re.sub(r'\s', '', emails)}\n")
subprocess.run(["systemctl", "restart", "ichos-auth"], check=True)
print("Saved, and sign-in restarted.")
