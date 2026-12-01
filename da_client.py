"""DeviantArt API client — OAuth2 PKCE auth, Sta.sh upload, gallery publish."""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional

import requests

from app_paths import BASE_DIR

_SETTINGS_PATH = os.path.join(BASE_DIR, "da_settings.json")
_TOKENS_PATH = os.path.join(BASE_DIR, "da_tokens.json")

_DA_AUTH_URL = "https://www.deviantart.com/oauth2/authorize"
_DA_TOKEN_URL = "https://www.deviantart.com/oauth2/token"
_DA_SUBMIT_URL = "https://www.deviantart.com/api/v1/oauth2/stash/submit"
_DA_PUBLISH_URL = "https://www.deviantart.com/api/v1/oauth2/stash/publish"
_DA_FOLDERS_URL = "https://www.deviantart.com/api/v1/oauth2/gallery/folders"

_UA = "CaptionCreator/1.0"

# DeviantArt requires redirect_uri to match the registered value EXACTLY, including
# port — it has no loopback/wildcard-port exception (unlike e.g. Google's RFC 8252
# support). So the callback listener must bind a fixed port, and this exact URI
# (scheme + host + port, no trailing slash) must be registered at
# https://www.deviantart.com/studio/apps.
REDIRECT_PORT = 24858

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def load_client_id() -> Optional[str]:
    try:
        with open(_SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f).get("client_id") or None
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return None


def save_client_id(client_id: str) -> None:
    with open(_SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump({"client_id": client_id.strip()}, f)


# ---------------------------------------------------------------------------
# Token storage
# ---------------------------------------------------------------------------

def _load_tokens() -> Optional[dict]:
    try:
        with open(_TOKENS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _save_tokens(tokens: dict) -> None:
    with open(_TOKENS_PATH, "w", encoding="utf-8") as f:
        json.dump(tokens, f)


def da_logout() -> None:
    """Delete cached tokens so the next login triggers a fresh OAuth flow."""
    try:
        os.unlink(_TOKENS_PATH)
        log.info("Logged out — cached tokens removed.")
    except FileNotFoundError:
        log.info("No cached tokens found — already logged out.")


def _refresh_tokens(client_id: str, refresh_token: str) -> str:
    """Exchange refresh_token for a new access token, save it, and return it.
    Raises on any network/HTTP failure."""
    resp = requests.post(_DA_TOKEN_URL, data={
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
    }, headers={"User-Agent": _UA}, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    tokens = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", refresh_token),
        "expires_at": time.time() + int(data.get("expires_in", 3600)) - 30,
    }
    _save_tokens(tokens)
    return tokens["access_token"]


def da_ensure_silent_token(client_id: str) -> str:
    """Return a valid access token using only the cache or a silent refresh.
    Never opens a browser. Raises RuntimeError if interactive login is required."""
    tokens = _load_tokens()

    if tokens and time.time() < tokens.get("expires_at", 0):
        log.debug("Cached token is still valid.")
        return tokens["access_token"]

    if tokens and tokens.get("refresh_token"):
        log.info("Token expired — attempting silent refresh...")
        try:
            access_token = _refresh_tokens(client_id, tokens["refresh_token"])
            log.info("Token refreshed silently.")
            return access_token
        except Exception as exc:
            log.warning("Silent refresh failed: %s", exc)

    raise RuntimeError(
        "Not logged in to DeviantArt. Use the DA Login button to authenticate."
    )


# ---------------------------------------------------------------------------
# OAuth2 PKCE helpers
# ---------------------------------------------------------------------------

def _pkce_pair() -> tuple:
    """Return (code_verifier, code_challenge) strings."""
    verifier_bytes = secrets.token_bytes(64)
    verifier = base64.urlsafe_b64encode(verifier_bytes).rstrip(b"=").decode()
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


class _CallbackHandler(BaseHTTPRequestHandler):
    code: Optional[str] = None
    error: Optional[str] = None
    expected_state: Optional[str] = None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        if ("code" in params or "error" in params) and                 params.get("state", [None])[0] != _CallbackHandler.expected_state:
            # Not a response to the request we sent (stale tab, or a forged
            # request from another page) — ignore it and keep waiting.
            log.warning("Ignoring OAuth callback with a mismatched state parameter.")
            self.send_response(400)
            self.end_headers()
            return
        if "code" in params:
            _CallbackHandler.code = params["code"][0]
            log.info("Authorization code received from DeviantArt.")
            body = b"<h2>Authorized! You can close this tab.</h2>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif "error" in params:
            _CallbackHandler.error = params["error"][0]
            log.warning("DeviantArt returned an error in the callback: %s", _CallbackHandler.error)
            body = b"<h2>Authorization failed. You can close this tab.</h2>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            # Ignore browser noise (favicon, prefetch, etc.) — only act on the real callback
            self.send_response(204)
            self.end_headers()

    def log_message(self, *_):
        pass  # silence access log


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def da_authorize(client_id: str, open_browser=None) -> dict:
    """Run the PKCE authorization flow. Calls open_browser(url) or webbrowser.open(url)."""
    _CallbackHandler.code = None
    _CallbackHandler.error = None

    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(16)
    _CallbackHandler.expected_state = state

    try:
        server = HTTPServer(("127.0.0.1", REDIRECT_PORT), _CallbackHandler)
    except OSError as exc:
        log.error("Could not bind callback listener on port %d: %s", REDIRECT_PORT, exc)
        raise RuntimeError(
            f"Could not start the local OAuth callback listener on port "
            f"{REDIRECT_PORT} (it may already be in use by another program, "
            f"or another copy of Caption Creator): {exc}"
        ) from exc
    redirect_uri = f"http://127.0.0.1:{REDIRECT_PORT}"
    log.info("OAuth2 PKCE flow starting — callback listener on port %d", REDIRECT_PORT)

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "stash publish browse",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    auth_url = _DA_AUTH_URL + "?" + urllib.parse.urlencode(params)
    log.info("Auth URL: %s", auth_url)

    log.info("Opening browser for authorization...")
    log.info(
        "Tip: if DeviantArt shows a sign-up page, look for 'Sign In' or "
        "'Already a member?' to log into your existing account — "
        "the authorization will continue automatically."
    )
    if open_browser:
        open_browser(auth_url)
    else:
        webbrowser.open(auth_url)

    log.info("Waiting for authorization callback (5-minute timeout)...")
    # Watchdog: shut down the server after 5 minutes so the thread doesn't hang forever
    def _watchdog():
        log.error("Authorization timed out after 5 minutes — no callback received.")
        server.shutdown()
    watchdog = threading.Timer(300, _watchdog)
    watchdog.daemon = True
    watchdog.start()
    server.serve_forever()
    watchdog.cancel()
    server.server_close()

    if _CallbackHandler.error:
        log.error("Authorization failed — DeviantArt returned error: %s", _CallbackHandler.error)
        raise RuntimeError(f"DeviantArt authorization failed: {_CallbackHandler.error}")
    if not _CallbackHandler.code:
        raise RuntimeError("DeviantArt authorization timed out or was cancelled.")

    log.info("Callback received — exchanging code for tokens...")
    try:
        resp = requests.post(_DA_TOKEN_URL, data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code": _CallbackHandler.code,
            "code_verifier": verifier,
        }, headers={"User-Agent": _UA}, timeout=15)
        resp.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Token exchange failed (HTTP %s): %s", exc.response.status_code, exc.response.text)
        raise
    except Exception as exc:
        log.error("Token exchange request failed: %s", exc)
        raise
    data = resp.json()

    tokens = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "expires_at": time.time() + int(data.get("expires_in", 3600)) - 30,
    }
    _save_tokens(tokens)
    log.info("Login successful — token saved, expires in %ds.", int(data.get("expires_in", 3600)))
    return tokens


def da_has_cached_token() -> bool:
    """Return True if a non-expired token exists in the cache (no network call)."""
    tokens = _load_tokens()
    return bool(tokens and time.time() < tokens.get("expires_at", 0))


class StashId(str):
    """A Sta.sh stackid (it's a str, as before) that also carries the
    submission's itemid — /stash/publish is documented as taking itemid."""
    itemid: Optional[str] = None


_TAG_RE = re.compile(r"[^A-Za-z0-9_]+")


def clean_tags(text) -> list:
    """DeviantArt tags: letters, numbers and underscores only. Accepts a
    comma/space separated string or a list; drops duplicates and blanks."""
    if isinstance(text, (list, tuple)):
        parts = list(text)
    elif re.search(r"[,#\n]", text or ""):
        # "pink pill, sissy" -> pink_pill, sissy
        parts = [re.sub(r"\s+", "_", p.strip()) for p in re.split(r"[,#\n]+", text)]
    else:
        parts = (text or "").split()   # space-separated, like DeviantArt's own tag box
    seen, out = set(), []
    for p in parts:
        tag = _TAG_RE.sub("", str(p).replace("-", "_"))[:50]
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out[:30]


_UPLOAD_TIMEOUT = (180, 300)


def submit_fields(title: str, artist_comments: str = "", tags=None,
                  options: Optional[dict] = None) -> list:
    """Form fields for /stash/submit. options (all optional): original_url
    (where the picture was first posted), noai (bool: not for AI datasets),
    ai_generated (bool), stash_stack (name of a Sta.sh stack to put it in)."""
    o = dict(options or {})
    data: list = [("title", title or "Caption Creator Upload")]
    if artist_comments:
        data.append(("artist_comments", artist_comments))
    data += [("tags[]", t) for t in clean_tags(tags or [])]
    if (o.get("original_url") or "").startswith(("http://", "https://")):
        data.append(("original_url", o["original_url"]))
    if o.get("noai"):      # only sent when on: never overrides an account-wide NoAI
        data.append(("noai", "true"))
    if "ai_generated" in o:
        data.append(("is_ai_generated", "true" if o["ai_generated"] else "false"))
    if (o.get("stash_stack") or "").strip():
        data.append(("stack", o["stash_stack"].strip()[:100]))
    return data


def da_stash_submit(access_token: str, file_path: str, title: str,
                     artist_comments: str = "", tags: Optional[list] = None,
                     options: Optional[dict] = None) -> str:
    """Upload file to Sta.sh as a private submission. Returns the stackid (a
    StashId, whose .itemid is the submission's itemid). options: see
    submit_fields."""
    file_size = os.path.getsize(file_path)
    log.info("Uploading %s (%.1f KB) to Sta.sh as '%s'...",
             os.path.basename(file_path), file_size / 1024, title or "Caption Creator Upload")
    headers = {
        "Authorization": f"Bearer {access_token}",
        "User-Agent": _UA,
        "Accept-Encoding": "gzip",
    }
    data = submit_fields(title, artist_comments, tags, options)
    delay = 1.0
    for attempt in range(3):
        log.info("Sta.sh submit attempt %d/3...", attempt + 1)
        try:
            with open(file_path, "rb") as fh:
                fname = os.path.basename(file_path)
                resp = requests.post(
                    _DA_SUBMIT_URL,
                    headers=headers,
                    # /stash/submit's schema is additionalProperties:false and has no
                    # is_mature field — that's a /stash/publish-time attribute, not submit-time.
                    data=data,
                    files={"file": (fname, fh)},
                    # (connect, read): the connect value is also how long one write
                    # of the upload may stall — an 80 MB GIF on a slow line needs room.
                    timeout=_UPLOAD_TIMEOUT,
                )
        except requests.exceptions.ConnectionError as e:
            # The file didn't finish sending (a dropped connection or a stalled
            # write), so nothing was created on Sta.sh: safe to send it again.
            # A read timeout after the whole file went up is not retried — that
            # upload may have gone through.
            if attempt == 2:
                raise
            log.warning("Upload interrupted (%s) — retrying in %.0fs...", e, delay)
            time.sleep(delay)
            delay *= 2
            continue
        log.debug("Sta.sh response: HTTP %d", resp.status_code)
        if resp.status_code == 401:
            log.error("HTTP 401 Unauthorized — token may be expired or revoked. Try DA Login again.")
            resp.raise_for_status()
        if resp.status_code == 403:
            log.error("HTTP 403 Forbidden — check that your app has 'stash' scope. Body: %s", resp.text[:300])
            resp.raise_for_status()
        if resp.status_code == 429:
            log.warning("Rate limited — retrying in %.0fs...", delay)
            time.sleep(delay)
            delay *= 2
            continue
        if (resp.status_code == 400 and "original_url" in resp.text
                and any(k == "original_url" for k, _v in data)):
            # Apps can limit original links to a whitelist; send it without.
            log.warning("Sta.sh refused the original link — sending without it.")
            data = [(k, v) for k, v in data if k != "original_url"]
            continue
        if resp.status_code >= 400:
            log.error("HTTP %d error from Sta.sh: %s", resp.status_code, resp.text[:500])
            resp.raise_for_status()
        try:
            result = resp.json()
        except Exception:
            log.error("Non-JSON response from Sta.sh: %s", resp.text[:300])
            raise RuntimeError(f"Unexpected response from Sta.sh (HTTP {resp.status_code})")
        if result.get("status") != "success":
            log.error("Sta.sh returned non-success: %s", result)
            raise RuntimeError(f"Sta.sh submit error: {result}")
        data = result
        # Only "status" and "itemid" are guaranteed by the API — "stackid" is optional,
        # but we need it to publish, so fail clearly rather than KeyError-ing.
        if "stackid" not in data:
            log.error("Sta.sh response missing stackid: %s", data)
            raise RuntimeError(
                f"Sta.sh submit succeeded (itemid={data.get('itemid')}) but returned no "
                "stackid, so it can't be published."
            )
        log.info("Upload successful — itemid=%s  stackid=%s", data.get("itemid"), data["stackid"])
        out = StashId(str(data["stackid"]))
        out.itemid = str(data["itemid"]) if data.get("itemid") is not None else None
        return out
    raise RuntimeError("DeviantArt upload failed after 3 attempts.")


MATURE_LEVELS = ("strict", "moderate")
# /stash/publish display_resolution: 0 = original size, 1-8 = these widths.
DISPLAY_SIZES = {0: "Original", 1: "400px", 2: "600px", 3: "800px", 4: "900px",
                 5: "1024px", 6: "1280px", 7: "1600px", 8: "1920px"}
LICENSE_MODIFY = ("yes", "share", "no")
MATURE_CLASSES = ("nudity", "sexual", "gore", "language", "ideology")


def publish_fields(stackid: str, options: Optional[dict] = None) -> list:
    """Form fields for /stash/publish. options (all optional):
    mature (bool, default True — this is an adults-only app), mature_level,
    mature_classes (list), tags (list/str), galleryids (list), ai_generated
    (bool), allow_comments (bool), feature (bool), display_resolution (0-8,
    see DISPLAY_SIZES), add_watermark (bool, needs a display_resolution),
    allow_free_download (bool), noai (bool), location_tag (str), license
    ({"creative_commons": bool, "commercial": bool, "modify": yes/share/no})."""
    o = dict(options or {})
    mature = bool(o.get("mature", True))
    fields = [("stackid", str(stackid)), ("agree_tos", "true"), ("agree_submission", "true"),
              ("is_mature", "true" if mature else "false")]
    itemid = getattr(stackid, "itemid", None) or o.get("itemid")
    if itemid:
        fields.append(("itemid", str(itemid)))
    if mature:
        level = o.get("mature_level", "strict")
        fields.append(("mature_level", level if level in MATURE_LEVELS else "strict"))
        fields += [("mature_classification[]", c) for c in o.get("mature_classes", ["sexual"])
                   if c in MATURE_CLASSES]
    fields += [("tags[]", t) for t in clean_tags(o.get("tags") or [])]
    fields += [("galleryids[]", g) for g in o.get("galleryids") or [] if g]
    if "ai_generated" in o:
        fields.append(("is_ai_generated", "true" if o["ai_generated"] else "false"))
    if "allow_comments" in o:
        fields.append(("allow_comments", "true" if o["allow_comments"] else "false"))
    if "feature" in o:
        fields.append(("feature", "true" if o["feature"] else "false"))
    for key in ("allow_free_download", "noai"):   # only sent when on
        if o.get(key):
            fields.append((key, "true"))
    try:
        size = int(o.get("display_resolution") or 0)
    except (TypeError, ValueError):
        size = 0
    if size in DISPLAY_SIZES and size:
        fields.append(("display_resolution", str(size)))
        if o.get("add_watermark"):
            fields.append(("add_watermark", "true"))
    lic = o.get("license") or {}
    if lic.get("creative_commons"):
        fields += [("license_options[creative_commons]", "true"),
                   ("license_options[commercial]", "true" if lic.get("commercial") else "false"),
                   ("license_options[modify]", lic.get("modify") if lic.get("modify")
                    in LICENSE_MODIFY else "no")]
    if (o.get("location_tag") or "").strip():
        fields.append(("location_tag", o["location_tag"].strip()[:100]))
    return fields


def _folder_entries(raw: list, parent: str = "") -> list:
    """Flatten DeviantArt folder objects (with their "subfolders") into
    [{"id", "name", "parent", "premium"}] in gallery order, each subfolder
    right after its parent. premium: "", "watchers" or "paid"."""
    out = []
    for f in raw or []:
        if not f.get("folderid"):
            continue
        name = f.get("name") or "Untitled"
        out.append({"id": f["folderid"], "name": name, "parent": parent,
                    "premium": (f.get("premium_folder_data") or {}).get("type") or ""})
        out += _folder_entries(f.get("subfolders"), name)
    return out


def da_gallery_folder_list(access_token: str) -> list:
    """Every gallery folder of the logged-in user, subfolders included:
    [{"id", "name", "parent", "premium"}] (see _folder_entries). Needs the
    "browse" scope — raises requests.HTTPError (403) for an older login."""
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": _UA}
    raw, offset = [], 0
    for _page in range(10):
        resp = requests.get(_DA_FOLDERS_URL, headers=headers, timeout=30,
                            params={"limit": 50, "offset": offset, "calculate_size": "false"})
        resp.raise_for_status()
        data = resp.json()
        raw += data.get("results", [])
        if not data.get("has_more"):
            break
        offset = data.get("next_offset") or offset + 50
    return _folder_entries(raw)


def da_gallery_folders(access_token: str) -> list:
    """[(folderid, name)] of the logged-in user's gallery folders,
    subfolders included."""
    return [(f["id"], f["name"]) for f in da_gallery_folder_list(access_token)]


def da_gallery_titles(access_token: str, progress=None) -> list:
    """[{"title", "date", "url"}] of every deviation in the logged-in user's
    gallery, for the title archive. Needs the "browse" scope. `progress(n)`
    is called with the count so far."""
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": _UA}
    api = "https://www.deviantart.com/api/v1/oauth2"
    resp = requests.get(api + "/user/whoami", headers=headers, timeout=30)
    resp.raise_for_status()
    username = resp.json()["username"]
    items, offset = [], 0
    for _page in range(500):
        for attempt in range(5):
            resp = requests.get(api + "/gallery/all", headers=headers, timeout=30,
                                params={"username": username, "offset": offset, "limit": 24,
                                        "mature_content": "true"})
            if resp.status_code != 429:
                break
            time.sleep(10 * (attempt + 1))      # rate limited: back off
        resp.raise_for_status()
        data = resp.json()
        for d in data.get("results", []):
            ts = int(d.get("published_time") or 0)
            items.append({"title": d.get("title") or "", "url": d.get("url") or "",
                          "date": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
                          if ts else ""})
        if progress:
            progress(len(items))
        if not data.get("has_more"):
            break
        offset = data.get("next_offset") or offset + 24
        time.sleep(0.5)
    return items


COMMON_TAGS_PATH = os.path.join(BASE_DIR, "da_common_tags.json")
# Tags whose deviations show what TG caption posts are tagged with.
TAG_SEEDS = ("tgcaption", "tgtf", "xchange", "bodyswap", "genderswap", "tgcaptions")
_COMMON_TAGS_MAX_AGE = 7 * 24 * 3600


def da_common_tags(access_token: str, refresh: bool = False, pages: int = 3) -> list:
    """[(tag, count)] — the tags most used on recent TG caption deviations,
    most common first. Read from TAG_SEEDS' deviations (24 a page) and
    cached for a week in da_common_tags.json."""
    if not refresh:
        try:
            with open(COMMON_TAGS_PATH, encoding="utf-8") as f:
                cached = json.load(f)
            if time.time() - cached.get("time", 0) < _COMMON_TAGS_MAX_AGE and cached.get("tags"):
                return [tuple(t) for t in cached["tags"]]
        except (OSError, ValueError):
            pass
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": _UA}
    api = "https://www.deviantart.com/api/v1/oauth2"
    ids = []
    for seed in TAG_SEEDS:
        offset = 0
        for _page in range(pages):
            resp = requests.get(api + "/browse/tags", headers=headers, timeout=30,
                                params={"tag": seed, "offset": offset, "limit": 24,
                                        "mature_content": "true"})
            if resp.status_code == 429:
                time.sleep(10)
                continue
            resp.raise_for_status()
            data = resp.json()
            ids += [d["deviationid"] for d in data.get("results", []) if d.get("deviationid")]
            if not data.get("has_more"):
                break
            offset = data.get("next_offset") or offset + 24
            time.sleep(0.5)
    ids = list(dict.fromkeys(ids))
    counts: dict = {}
    for start in range(0, len(ids), 10):
        resp = requests.get(api + "/deviation/metadata", headers=headers, timeout=30,
                            params={"deviationids[]": ids[start:start + 10],
                                    "mature_content": "true"})
        if resp.status_code == 429:
            time.sleep(10)
            continue
        resp.raise_for_status()
        for meta in resp.json().get("metadata", []):
            for tag in {t.get("tag_name", "").lower() for t in meta.get("tags", [])}:
                if tag:
                    counts[tag] = counts.get(tag, 0) + 1
        time.sleep(0.5)
    tags = sorted(((t, n) for t, n in counts.items() if n >= 2), key=lambda tn: -tn[1])[:300]
    try:
        with open(COMMON_TAGS_PATH, "w", encoding="utf-8") as f:
            json.dump({"time": time.time(), "tags": tags}, f)
    except OSError:
        pass
    return tags


def da_stash_publish(access_token: str, stackid: str, options: Optional[dict] = None) -> str:
    """Publish a Sta.sh item to the gallery. Returns deviation URL. Marked
    mature unless options say otherwise — see publish_fields."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "User-Agent": _UA,
        "Accept-Encoding": "gzip",
    }
    resp = requests.post(
        _DA_PUBLISH_URL,
        headers=headers,
        data=publish_fields(stackid, options),
        timeout=30,
    )
    if resp.status_code >= 400:
        log.error("HTTP %d from Sta.sh publish: %s", resp.status_code, resp.text[:500])
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") != "success":
        raise RuntimeError(f"Sta.sh publish error: {data}")
    return data.get("url", "https://www.deviantart.com/notifications/feedback")
