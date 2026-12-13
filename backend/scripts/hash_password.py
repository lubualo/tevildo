"""
Generate auth credentials for Tevildo.

Usage (inside the backend container, or anywhere with argon2-cffi):
    python -m scripts.hash_password [username]

Prompts for the password (twice, not echoed) and prints env lines for
backend/.env (local) or the Vercel project env vars (prod):

    TEVILDO_USERNAME=...
    TEVILDO_PASSWORD_HASH='$argon2id$...'
    SESSION_SECRET='...'

Values are single-quoted so docker compose and python-dotenv take the `$`
characters literally. In the Vercel dashboard, paste them without quotes.
"""
import getpass
import secrets
import sys

from argon2 import PasswordHasher

MIN_PASSWORD_LENGTH = 12


def main() -> int:
    username = sys.argv[1] if len(sys.argv) > 1 else input("Username: ").strip()
    if not username:
        print("Username is required.", file=sys.stderr)
        return 1

    password = getpass.getpass("Password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("Passwords do not match.", file=sys.stderr)
        return 1

    print()
    print(f"TEVILDO_USERNAME={username}")
    print(f"TEVILDO_PASSWORD_HASH='{PasswordHasher().hash(password)}'")
    print(f"SESSION_SECRET='{secrets.token_urlsafe(48)}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
