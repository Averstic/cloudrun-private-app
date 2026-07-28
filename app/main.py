"""
A minimal private web app for Cloud Run, with a small guessing game behind
the auth wall so there is something to actually look at.

Auth modes (set via the AUTH_MODE env var):
  iap    - Trust Identity-Aware Proxy. Verifies the signed IAP JWT on every
           request. This is the recommended production mode.
  basic  - HTTP Basic auth against BASIC_AUTH_USER / BASIC_AUTH_PASSWORD.
           Fine for a demo or staging box; not for customer data.
  none   - No auth at all. Local development only.
"""

import hashlib
import hmac
import logging
import os
import secrets
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")

AUTH_MODE = os.environ.get("AUTH_MODE", "none").lower()
IAP_AUDIENCE = os.environ.get("IAP_AUDIENCE", "")
BASIC_AUTH_USER = os.environ.get("BASIC_AUTH_USER", "")
BASIC_AUTH_PASSWORD = os.environ.get("BASIC_AUTH_PASSWORD", "")

# Highest number the game will pick. 100 means a perfect binary search wins
# in 7 guesses, which is the "par" shown in the UI.
GAME_MAX = 100
GAME_PAR = 7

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
# Game
# --------------------------------------------------------------------------
# The answer is *derived*, never stored. Cloud Run scales to zero and runs
# many instances behind one URL, so a dict of in-flight games in process
# memory would either vanish between guesses or disagree across instances.
# HMAC(secret, user + game_id) gives every instance the same answer for the
# same game without a database.
#
# Falling back to K_REVISION means the key is stable for the life of a
# revision; deploying mid-game reshuffles answers, which is fine for a toy.
GAME_SECRET = (
    os.environ.get("GAME_SECRET") or os.environ.get("K_REVISION") or "local-dev"
)


def _answer_for(user: str, game_id: str) -> int:
    digest = hmac.new(
        GAME_SECRET.encode(), f"{user}:{game_id}".encode(), hashlib.sha256
    ).digest()
    return int.from_bytes(digest[:8], "big") % GAME_MAX + 1


class GuessRequest(BaseModel):
    # game_id is opaque to the server - the browser makes one up per game.
    game_id: str = Field(min_length=1, max_length=64)
    guess: int = Field(ge=1, le=GAME_MAX)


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
    * {{ box-sizing: border-box; }}
    body {{ font-family: ui-sans-serif, system-ui, sans-serif; margin: 0;
           display: grid; place-items: center; min-height: 100vh;
           background: #0f172a; color: #e2e8f0; }}
    .card {{ background: #1e293b; padding: 2.5rem 3rem; border-radius: 12px;
            border: 1px solid #334155; width: min(32rem, calc(100vw - 2rem)); }}
    h1 {{ margin: 0 0 .25rem; font-size: 1.5rem; }}
    .sub {{ margin: 0 0 1.5rem; color: #94a3b8; font-size: .9rem; }}
    code {{ background: #0f172a; padding: .15rem .4rem; border-radius: 4px;
           color: #7dd3fc; }}
    form {{ display: flex; gap: .5rem; }}
    input {{ flex: 1; min-width: 0; background: #0f172a; color: #e2e8f0;
            border: 1px solid #334155; border-radius: 8px; padding: .6rem .8rem;
            font: inherit; font-variant-numeric: tabular-nums; }}
    input:focus {{ outline: 2px solid #7dd3fc; outline-offset: -1px; }}
    button {{ background: #7dd3fc; color: #0f172a; border: 0; border-radius: 8px;
             padding: .6rem 1.1rem; font: inherit; font-weight: 600;
             cursor: pointer; }}
    button:disabled {{ opacity: .4; cursor: default; }}
    .feedback {{ margin: 1.25rem 0 0; min-height: 1.5rem; font-size: 1.05rem; }}
    .feedback.win {{ color: #86efac; font-weight: 600; }}
    .feedback.err {{ color: #fca5a5; }}
    .history {{ display: flex; flex-wrap: wrap; gap: .4rem; margin-top: .9rem;
               padding: 0; list-style: none; }}
    .history li {{ background: #0f172a; border: 1px solid #334155;
                  border-radius: 999px; padding: .15rem .7rem; font-size: .8rem;
                  color: #94a3b8; font-variant-numeric: tabular-nums; }}
    footer {{ margin-top: 2rem; padding-top: 1rem; border-top: 1px solid #334155;
             color: #94a3b8; font-size: .75rem; line-height: 1.8; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Guess the number</h1>
    <p class="sub">I picked one between 1 and {GAME_MAX}. Par is {GAME_PAR} guesses.</p>

    <form id="game">
      <input id="guess" type="number" min="1" max="{GAME_MAX}"
             placeholder="1-{GAME_MAX}" autocomplete="off" autofocus>
      <button id="submit" type="submit">Guess</button>
    </form>

    <p class="feedback" id="feedback"></p>
    <ul class="history" id="history"></ul>

    <footer>
      Signed in as <code>{user}</code> &middot;
      auth <code>{AUTH_MODE}</code> &middot;
      revision <code>{revision}</code>
    </footer>
  </div>

  <script>
    const MAX = {GAME_MAX};
    const form = document.getElementById("game");
    const input = document.getElementById("guess");
    const submit = document.getElementById("submit");
    const feedback = document.getElementById("feedback");
    const history = document.getElementById("history");
    let gameId, tries, done;

    function newGame() {{
      gameId = crypto.randomUUID();
      tries = 0;
      done = false;
      history.replaceChildren();
      feedback.className = "feedback";
      feedback.textContent = "";
      submit.disabled = false;
      submit.textContent = "Guess";
      input.value = "";
      input.disabled = false;
      input.focus();
    }}

    function record(guess, result) {{
      const li = document.createElement("li");
      li.textContent = guess + " \\u2192 " + result;
      history.append(li);
    }}

    form.addEventListener("submit", async (event) => {{
      event.preventDefault();
      if (done) {{ newGame(); return; }}

      const guess = Number(input.value);
      if (!Number.isInteger(guess) || guess < 1 || guess > MAX) {{
        feedback.className = "feedback err";
        feedback.textContent = "Pick a whole number from 1 to " + MAX + ".";
        return;
      }}

      submit.disabled = true;
      try {{
        const response = await fetch("/api/guess", {{
          method: "POST",
          headers: {{ "content-type": "application/json" }},
          body: JSON.stringify({{ game_id: gameId, guess }}),
        }});
        if (!response.ok) throw new Error("HTTP " + response.status);
        const data = await response.json();
        tries += 1;

        if (data.result === "correct") {{
          record(guess, "correct");
          done = true;
          input.disabled = true;
          feedback.className = "feedback win";
          feedback.textContent =
            "Got it in " + tries + (tries === 1 ? " guess" : " guesses") + "!";
          submit.textContent = "Play again";
        }} else {{
          record(guess, data.result);
          feedback.className = "feedback";
          feedback.textContent = "Go " + data.result + ".";
          input.value = "";
        }}
      }} catch (error) {{
        feedback.className = "feedback err";
        feedback.textContent = "Could not reach the server (" + error.message + ").";
      }} finally {{
        submit.disabled = false;
        input.focus();
      }}
    }});

    newGame();
  </script>
</body>
</html>"""


@app.post("/api/guess")
def api_guess(body: GuessRequest, user: str = Depends(current_user)) -> dict:
    """Score one guess. Stateless: the answer is re-derived on every call."""
    answer = _answer_for(user, body.game_id)
    if body.guess == answer:
        return {"result": "correct", "answer": answer}
    return {"result": "higher" if body.guess < answer else "lower"}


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
