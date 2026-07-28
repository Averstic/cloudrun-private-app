"""
A minimal private web app for Cloud Run.

Auth modes (set via the AUTH_MODE env var):
  iap    - Trust Identity-Aware Proxy. Verifies the signed IAP JWT on every
           request. This is the recommended production mode.
  basic  - HTTP Basic auth against BASIC_AUTH_USER / BASIC_AUTH_PASSWORD.
           Fine for a demo or staging box; not for customer data.
  none   - No auth at all. Local development only.
"""

import logging
import os
import secrets
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

AUTH_MODE = os.environ.get("AUTH_MODE", "none").lower()
IAP_AUDIENCE = os.environ.get("IAP_AUDIENCE", "")
BASIC_AUTH_USER = os.environ.get("BASIC_AUTH_USER", "")
BASIC_AUTH_PASSWORD = os.environ.get("BASIC_AUTH_PASSWORD", "")

app = FastAPI(title="Private Cloud Run App", docs_url=None, redoc_url=None)
basic_scheme = HTTPBasic(auto_error=False)

# Google publishes the IAP signing keys here.
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------
def _verify_iap(request: Request) -> str:
    """Verify the IAP assertion header and return the user's email."""
    assertion = request.headers.get("x-goog-iap-jwt-assertion")
    if not assertion:
        # No header means the request did not come through IAP. If someone can
        # reach the container directly, IAP is not actually protecting you.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing IAP assertion")

    # Imported lazily so `AUTH_MODE=none` works without google-auth installed.
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_token(
            assertion,
            google_requests.Request(),
            audience=IAP_AUDIENCE or None,
            certs_url=IAP_CERTS_URL,
        )
    except Exception as exc:  # noqa: BLE001 - surface the reason in logs
        log.warning("IAP verification failed: %s", exc)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid IAP assertion")

    if IAP_AUDIENCE and claims.get("aud") != IAP_AUDIENCE:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Audience mismatch")

    return claims.get("email", "unknown")


def _verify_basic(credentials: Optional[HTTPBasicCredentials]) -> str:
    if not credentials:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Not authenticated",
            headers={"WWW-Authenticate": "Basic"},
        )
    user_ok = secrets.compare_digest(credentials.username, BASIC_AUTH_USER)
    pass_ok = secrets.compare_digest(credentials.password, BASIC_AUTH_PASSWORD)
    if not (user_ok and pass_ok):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def current_user(
    request: Request,
    credentials: Optional[HTTPBasicCredentials] = Depends(basic_scheme),
) -> str:
    if AUTH_MODE == "iap":
        return _verify_iap(request)
    if AUTH_MODE == "basic":
        return _verify_basic(credentials)
    return "local-dev"


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    """Unauthenticated health check. Keep this open so probes can reach it."""
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(user: str = Depends(current_user)) -> str:
    revision = os.environ.get("K_REVISION", "local")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Private App</title>
  <style>
    body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 0;
           display: grid; place-items: center; min-height: 100vh;
           background: #0f172a; color: #e2e8f0; }}
    .card {{ background: #1e293b; padding: 2.5rem 3rem; border-radius: 12px;
            border: 1px solid #334155; max-width: 32rem; }}
    h1 {{ margin: 0 0 .5rem; font-size: 1.5rem; }}
    code {{ background: #0f172a; padding: .15rem .4rem; border-radius: 4px;
           color: #7dd3fc; }}
    dt {{ color: #94a3b8; font-size: .8rem; text-transform: uppercase;
         letter-spacing: .05em; margin-top: 1rem; }}
    dd {{ margin: .2rem 0 0; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>You're in.</h1>
    <p>This page is only reachable by authorized users.</p>
    <dl>
      <dt>Signed in as</dt><dd><code>{user}</code></dd>
      <dt>Auth mode</dt><dd><code>{AUTH_MODE}</code></dd>
      <dt>Revision</dt><dd><code>{revision}</code></dd>
    </dl>
  </div>
</body>
</html>"""


@app.get("/whoami")
def whoami(request: Request, user: str = Depends(current_user)) -> dict:
    """Useful for debugging what IAP is actually sending you."""
    return {
        "user": user,
        "auth_mode": AUTH_MODE,
        "iap_email_header": request.headers.get("x-goog-authenticated-user-email"),
        "revision": os.environ.get("K_REVISION", "local"),
    }


if __name__ == "__main__":
    import uvicorn

    # Cloud Run sets PORT. Binding to 0.0.0.0 is mandatory.
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
