"""Bounded, private transport from the Telegram bot to its PDF worker."""
from __future__ import annotations

import os
from urllib.parse import urlsplit

import httpx

MAX_PDF_BYTES = 40 * 1024 * 1024


async def request_pilot_pdf(*, story_id: int, owner_id: int) -> bytes:
    url = urlsplit(os.environ["LL_PILOT_PDF_WORKER_URL"])
    token = os.environ["LL_PDF_INTERNAL_TOKEN"]
    if (
        url.scheme != "http" or not (url.hostname or "").endswith(".railway.internal")
        or url.username is not None or url.password is not None
        or url.path not in {"", "/"} or url.query or url.fragment or len(token) < 32
    ):
        raise ValueError("PDF worker must use private Railway networking")
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(45.0, connect=4.0), trust_env=False, follow_redirects=False,
    ) as client:
        async with client.stream(
            "POST", f"{url.scheme}://{url.netloc}/internal/pdf",
            json={"story_id": story_id, "owner_id": owner_id},
            headers={"Authorization": "Bearer " + token},
        ) as response:
            if response.status_code in {404, 409}:
                raise PermissionError("Book materials are not ready")
            response.raise_for_status()
            if response.headers.get("content-type") != "application/pdf":
                raise ValueError("Invalid PDF content type")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_PDF_BYTES:
                    raise ValueError("PDF exceeds the delivery limit")
                data.extend(chunk)
    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF reply")
    return bytes(data)
