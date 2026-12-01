import os

from fastapi import Header, HTTPException

API_KEY = os.getenv("AUDITIQ_API_KEY", "dev-auditiq-key")


def require_api_key(x_api_key: str | None = Header(default=None)):
    """Simple API-key check for /api routes.

    Default key is `dev-auditiq-key` (see .env.example). This is a demo
    control only — it is not production-grade authentication.
    """
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header")
    return x_api_key
