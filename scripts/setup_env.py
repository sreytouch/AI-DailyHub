"""Prepare a local .env without printing credentials or replacing existing values."""
from pathlib import Path
import os
import secrets
from urllib.parse import quote


def prepare(root: Path) -> Path:
    target = root / ".env"
    lines = (target if target.exists() else root / ".env.example").read_text().splitlines()
    values = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    changes = {}
    for key in ("AUTH_SECRET", "POSTGRES_PASSWORD", "REDIS_PASSWORD"):
        if not values.get(key):
            changes[key] = secrets.token_hex(32)
    values.update(changes)
    if not values.get("DATABASE_URL"):
        user = quote(values.get("POSTGRES_USER", "dailyhub"), safe="")
        password = quote(values["POSTGRES_PASSWORD"], safe="")
        database = quote(values.get("POSTGRES_DB", "dailyhub"), safe="")
        changes["DATABASE_URL"] = f"postgresql+asyncpg://{user}:{password}@localhost:{values.get('POSTGRES_PORT', '55432')}/{database}"
    if not values.get("REDIS_URL"):
        password = quote(values["REDIS_PASSWORD"], safe="")
        changes["REDIS_URL"] = f"redis://:{password}@localhost:{values.get('REDIS_PORT', '56379')}/0"
    written = set()
    result = []
    for line in lines:
        key = line.split("=", 1)[0] if "=" in line else ""
        if key in changes:
            result.append(f"{key}={changes[key]}")
            written.add(key)
        else:
            result.append(line)
    result.extend(f"{key}={value}" for key, value in changes.items() if key not in written)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write("\n".join(result) + "\n")
    target.chmod(0o600)
    return target


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1])
    print("Prepared .env with private local credentials. Existing values were preserved.")
    print("Run docker compose up --build, then open http://localhost:3000.")
