"""Create .env for local development with fresh secrets. Never overwrites an existing file."""
import secrets
from pathlib import Path

path = Path(__file__).resolve().parent.parent / ".env"
try:
    with path.open("x", encoding="utf-8") as f:
        f.write(f"DEBUG=true\nSECRET_KEY={secrets.token_urlsafe(50)}\nDEMO_MODE=true\n"
                f"OWNER_USERNAME=owner\nOWNER_PASSWORD={secrets.token_urlsafe(14)}\n")
    print("Created .env. The staff username and password are OWNER_USERNAME and OWNER_PASSWORD in that file.")
except FileExistsError:
    print(".env already exists, so nothing was changed.")
