"""How the `podium` command and a running Podium recognise each other.

Imports next to nothing: when Podium already runs, `podium` only has to open a browser.
"""

import hashlib
import hmac
import http.client
import json
import secrets

from app import appkey

LAUNCH_SECONDS = 5 * 60


def new_launch_code() -> str:
    """Made by the `podium` command, which can read the app key, and good for one sign-in."""
    return appkey.sign("launch", {"once": secrets.token_urlsafe(16)}, LAUNCH_SECONDS)


def health_proof(nonce: str, port: int) -> str:
    """Only this install can make it. Tied to the port, so another program cannot pass one along."""
    return hmac.new(appkey.derive("health"), f"{nonce}:{port}".encode(), hashlib.sha256).hexdigest()


def is_ours(port: int) -> bool:
    """Another program on the port must never receive a launch code, so it has to prove itself first."""
    nonce = secrets.token_urlsafe(16)
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", f"/api/health?nonce={nonce}")
        proof = str(json.loads(connection.getresponse().read(10_000))["proof"])
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return False
    finally:
        connection.close()
    return hmac.compare_digest(proof.encode(), health_proof(nonce, port).encode())
