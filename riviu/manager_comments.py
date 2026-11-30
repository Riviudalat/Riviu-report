"""Comments Riviu Manager posted under the partners' posts: partner reports and their public links.

Riviu Data (repo Riviu_Data_App, docs/manager-api.md §7) keeps, for every comment the Manager posts, the
comment's own link, the link of the post it is under (`post_url`) and 1–4 screenshots. It lists them at
GET /api/v1/manager/comments for a token that has only `binh_luan:xem`; nothing there is public. By the
owner's decision (27/11/2026) the public link a partner opens is made here: /comment/<key>
(riviu/api/comments.py) shows the screenshots, which this server reads through that token when the page
is opened. No screenshot is copied to disk (Riviu Data keeps them forever, on the same server); only the
comment list is kept, in data/manager_comments.json:

    {"version": 1, "since": "<largest updated_at seen>",
     "comments": {"<id>": {"id", "network", "commentUrl", "postUrl", "receivedAt", "updatedAt", "imageCount"}}}

A partner report lists the comments under its posts (CommentIndex): a comment is matched to a post by
the post's id (TikTok video/photo id, Threads shortcode), so a short or redirected link still matches. A
comment whose post is not in Riviu Data's TikTok/Threads tables (a viral post, account nurturing) is in
no report.

Server mode only, and off unless the token file is set:
    RIVIU_DATA_COMMENTS_TOKEN_FILE   file holding the Riviu Data token (binh_luan:xem only)
    RIVIU_DATA_API_URL               Riviu Data origin (default https://data.dalat.riviu.vn)
The token never appears in a log or an error message.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

import requests

from riviu import server_context as context
from riviu import server_mode
from riviu.workbook.atomic import write_json_atomic
from riviu.workbook.links import is_threads_link, normalize_threads_url, normalize_tiktok_url
from riviu.workbook.text import clean_text


LOGGER = logging.getLogger(__name__)

STATE_FILENAME = "manager_comments.json"
DEFAULT_API_URL = "https://data.dalat.riviu.vn"
FEED_PATH = "/api/v1/manager/comments"
# The periodic read; an export also reads first when the list is older than EXPORT_FRESH_SECONDS.
SYNC_SECONDS = 300
EXPORT_FRESH_SECONDS = 60
EXPORT_SYNC_WAIT_SECONDS = 8
PAGE_LIMIT = 500
# Safety stop for one read: 200 pages of PAGE_LIMIT; the next read continues from `since`.
MAX_PAGES = 200
HTTP_TIMEOUT = 20
# A comment's screenshot links are signed and expire; the page re-reads them after this long, and once
# more when a link has already expired.
DETAIL_TTL_SECONDS = 240
MAX_IMAGE_BYTES = 15 * 1024 * 1024
LINK_KEY_LABEL = b"riviu-reports/manager-comment-link/v1"
# <comment id>-<16 base64url characters of an HMAC of it under the server's secret key>.
TOKEN_PATTERN = re.compile(r"([1-9][0-9]{0,15})-([A-Za-z0-9_-]{16})")
TIKTOK_POST_ID = re.compile(r"/(?:video|photo)/([0-9]+)(?:/|$)", re.IGNORECASE)
TIKTOK_SHORT_HOSTS = {"vm.tiktok.com", "vt.tiktok.com"}
THREADS_POST_PATH = re.compile(r"/@[^/]+/post/([A-Za-z0-9_-]+)/?")


class CommentsUnavailable(Exception):
    """Riviu Data did not answer usefully (down, refused the token, odd reply). Never carries the token."""


@dataclass(frozen=True)
class CommentsConfig:
    api_url: str
    token: str

    def __repr__(self):
        return f"CommentsConfig(api_url={self.api_url!r}, token=<hidden>)"


ACTIVE: CommentsConfig | None = None


def load_config(env=None):
    """The config from the environment, or None (feature off). A bad token file is logged, never fatal:
    the reports work without comments."""
    env = os.environ if env is None else env
    token_file = str(env.get("RIVIU_DATA_COMMENTS_TOKEN_FILE", "")).strip()
    if not token_file or server_mode.ACTIVE is None:
        return None
    try:
        with open(token_file, encoding="utf-8") as stream:
            token = stream.read().strip()
    except OSError as error:
        LOGGER.error("Comment Manager tắt: không đọc được RIVIU_DATA_COMMENTS_TOKEN_FILE (%s): %s", token_file, error.strerror)
        return None
    if not token or any(character.isspace() for character in token):
        LOGGER.error("Comment Manager tắt: RIVIU_DATA_COMMENTS_TOKEN_FILE phải chứa đúng một token.")
        return None
    api_url = str(env.get("RIVIU_DATA_API_URL", "")).strip().rstrip("/") or DEFAULT_API_URL
    parsed = urlparse(api_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.path or parsed.query or parsed.username:
        LOGGER.error("Comment Manager tắt: RIVIU_DATA_API_URL phải là gốc http(s)://tên-miền, không có đường dẫn.")
        return None
    return CommentsConfig(api_url=api_url, token=token)


def activate_from_environment(env=None):
    global ACTIVE
    ACTIVE = load_config(env)
    return ACTIVE


# --- Riviu Data API -------------------------------------------------------------------


def _api_get(config, path, params=None, session=None):
    try:
        response = (session or requests).get(
            f"{config.api_url}{path}", params=params, timeout=HTTP_TIMEOUT, allow_redirects=False,
            headers={"Authorization": f"Bearer {config.token}", "Accept": "application/json"},
        )
    except requests.RequestException as error:
        raise CommentsUnavailable(f"Riviu Data không trả lời ({type(error).__name__})") from None
    return response


def _json_body(response):
    try:
        return response.json()
    except ValueError:
        raise CommentsUnavailable(f"Riviu Data trả về nội dung không phải JSON (HTTP {response.status_code})") from None


def _parse_time(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _record(item):
    """The stored fields of one feed item, or None when it has no usable id."""
    try:
        comment_id = int(item["id"])
    except (KeyError, TypeError, ValueError):
        return None
    if comment_id <= 0:
        return None
    images = item.get("images")
    return {
        "id": comment_id,
        "network": clean_text(item.get("network")),
        "commentUrl": clean_text(item.get("comment_url")),
        "postUrl": clean_text(item.get("post_url")),
        "receivedAt": clean_text(item.get("received_at")),
        "updatedAt": clean_text(item.get("updated_at")),
        "imageCount": len(images) if isinstance(images, list) else 0,
    }


def state_path(base_dir=None):
    return os.path.join(base_dir or context.EXCEL_DIR, "data", STATE_FILENAME)


def empty_state():
    return {"version": 1, "since": "", "syncedAt": "", "comments": {}}


def load_state(base_dir=None):
    path = state_path(base_dir)
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return empty_state()
    except (OSError, ValueError) as error:
        LOGGER.warning("Comment Manager: bỏ qua %s hỏng (%s); đọc lại từ đầu.", path, type(error).__name__)
        return empty_state()
    if not isinstance(data, dict) or not isinstance(data.get("comments"), dict):
        return empty_state()
    return {**empty_state(), **data}


_SYNC_LOCK = threading.Lock()


def sync(config=None, *, session=None, base_dir=None, now=None):
    """Read what Riviu Data changed since the last read into the state file; return how many comments changed.

    `since` is inclusive, so the newest comment comes back on every read (the same id is merged, not
    duplicated) and a screenshot sent late is never missed.
    """
    config = config or ACTIVE
    if config is None:
        return 0
    with _SYNC_LOCK:
        state = load_state(base_dir)
        comments = state["comments"]
        since = state.get("since") or ""
        newest = _parse_time(since) if since else None
        changed, cursor = 0, None
        for _page in range(MAX_PAGES):
            params = {"limit": PAGE_LIMIT, **({"cursor": cursor} if cursor else {"since": since} if since else {})}
            response = _api_get(config, FEED_PATH, params, session)
            if response.status_code != 200:
                raise CommentsUnavailable(f"Riviu Data trả HTTP {response.status_code} cho danh sách comment")
            body = _json_body(response)
            items = body.get("items") if isinstance(body, dict) else None
            if not isinstance(items, list):
                raise CommentsUnavailable("Danh sách comment của Riviu Data không đúng dạng")
            for item in items:
                record = _record(item) if isinstance(item, dict) else None
                if record is None:
                    continue
                key = str(record["id"])
                if comments.get(key) != record:
                    comments[key] = record
                    changed += 1
                updated = _parse_time(record["updatedAt"])
                if updated is not None and (newest is None or updated > newest):
                    newest, since = updated, record["updatedAt"]
            cursor = body.get("next")
            if not cursor:
                break
        state["since"] = since
        state["syncedAt"] = (now or datetime.now().astimezone()).isoformat(timespec="seconds")
        path = state_path(base_dir)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_json_atomic(path, state)
        return changed


def comment_detail(comment_id, *, config=None, session=None, fresh=False):
    """One comment with signed screenshot links (GET /api/v1/manager/comments/{id}), or None when
    Riviu Data has no such comment. Cached for DETAIL_TTL_SECONDS unless `fresh`."""
    config = config or ACTIVE
    if config is None:
        return None
    cached = _DETAIL_CACHE.get(comment_id)
    if cached and not fresh and cached[0] > time.monotonic():
        return cached[1]
    response = _api_get(config, f"{FEED_PATH}/{int(comment_id)}", session=session)
    if response.status_code == 404:
        _DETAIL_CACHE.pop(comment_id, None)
        return None
    if response.status_code != 200:
        raise CommentsUnavailable(f"Riviu Data trả HTTP {response.status_code} cho comment {int(comment_id)}")
    detail = _json_body(response)
    if not isinstance(detail, dict) or not isinstance(detail.get("images", []), list):
        raise CommentsUnavailable("Comment của Riviu Data không đúng dạng")
    if len(_DETAIL_CACHE) > 512:
        _DETAIL_CACHE.clear()
    _DETAIL_CACHE[comment_id] = (time.monotonic() + DETAIL_TTL_SECONDS, detail)
    return detail


_DETAIL_CACHE = {}


def _same_origin(url, config):
    try:
        target, origin = urlparse(url), urlparse(config.api_url)
    except ValueError:
        return False
    return (target.scheme, target.hostname, target.port) == (origin.scheme, origin.hostname, origin.port)


def comment_image(comment_id, image_id, *, config=None, session=None):
    """(bytes, content type) of one screenshot, 1280 px (Riviu Data's `large_url`), or None when the
    comment or the image does not exist. Only links on Riviu Data's own origin are fetched, without the
    token; an expired link is re-read once."""
    config = config or ACTIVE
    if config is None:
        return None
    for attempt in range(2):
        detail = comment_detail(comment_id, config=config, session=session, fresh=attempt > 0)
        if detail is None:
            return None
        image = next((item for item in detail.get("images", []) if isinstance(item, dict) and item.get("id") == image_id), None)
        if image is None:
            return None
        url = clean_text(image.get("large_url"))
        if not url or not _same_origin(url, config):
            raise CommentsUnavailable("Riviu Data trả link ảnh ngoài tên miền của nó")
        try:
            response = (session or requests).get(url, timeout=HTTP_TIMEOUT, allow_redirects=False)
        except requests.RequestException as error:
            raise CommentsUnavailable(f"Không tải được ảnh ({type(error).__name__})") from None
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if response.status_code == 200 and content_type.startswith("image/") and len(response.content) <= MAX_IMAGE_BYTES:
            return response.content, content_type
        if response.status_code not in {401, 403, 404, 410}:
            break
    raise CommentsUnavailable(f"Không tải được ảnh comment {int(comment_id)}")


# --- Public links ---------------------------------------------------------------------


def link_key():
    """The key that signs public comment links, derived from the server's secret key; None off server mode."""
    secret = server_mode.secret_key()
    return hmac.new(secret, LINK_KEY_LABEL, hashlib.sha256).digest() if secret else None


def comment_token(comment_id, key):
    mac = hmac.new(key, f"comment:{int(comment_id)}".encode(), hashlib.sha256).digest()
    return f"{int(comment_id)}-{base64.urlsafe_b64encode(mac[:12]).decode()}"


def comment_id_from_token(token, key=None):
    """The comment id a public link names, or None when the link was not made by this server."""
    match = TOKEN_PATTERN.fullmatch(token or "")
    key = key or link_key()
    if match is None or key is None:
        return None
    comment_id = int(match.group(1))
    return comment_id if hmac.compare_digest(comment_token(comment_id, key), token) else None


def public_comment_url(comment_id, key=None, origin=None):
    key = key or link_key()
    origin = origin or server_mode.ACTIVE.public_origin
    return f"{origin}/comment/{comment_token(comment_id, key)}"


# --- Matching comments to report rows ------------------------------------------------


def post_keys(platform, *urls):
    """The ids of the post these links point to: ('tiktok', video/photo id) or ('threads', shortcode); a
    TikTok short link no scan has resolved matches only the same short link."""
    keys = set()
    for url in urls:
        if platform == "tiktok":
            text = normalize_tiktok_url(url)
            if not text:
                continue
            parsed = urlparse(text)
            host = (parsed.hostname or "").casefold()
            match = TIKTOK_POST_ID.search(parsed.path)
            if match:
                keys.add(("tiktok", match.group(1)))
            elif host in TIKTOK_SHORT_HOSTS or parsed.path.startswith("/t/"):
                path = parsed.path.rstrip("/")
                if path:
                    keys.add(("tiktok-short", host.removeprefix("www.").removeprefix("m."), path))
        elif platform == "threads" and is_threads_link(url):
            match = THREADS_POST_PATH.fullmatch(urlparse(normalize_threads_url(url)).path)
            if match:
                keys.add(("threads", match.group(1)))
    return keys


def row_post_keys(platform, row):
    return post_keys(platform, row.get("LINK AIR", ""), row.get("_resolvedUrl", ""))


@dataclass(frozen=True)
class ReportComment:
    id: int
    comment_url: str
    post_url: str
    image_count: int
    public_url: str
    received_at: str


class CommentIndex:
    """The stored comments of one platform, by the post they are under."""

    def __init__(self, platform, records, link_for):
        self.platform = platform
        self._by_post = {}
        ordered = sorted(records, key=lambda record: (record.get("receivedAt") or "", record.get("id") or 0))
        for record in ordered:
            if record.get("network") not in {"", platform} or not (record.get("commentUrl") or record.get("imageCount")):
                continue
            keys = post_keys(platform, record.get("postUrl", ""))
            if not keys:
                continue
            comment = ReportComment(
                id=record["id"], comment_url=record.get("commentUrl", ""), post_url=record.get("postUrl", ""),
                image_count=int(record.get("imageCount") or 0), public_url=link_for(record["id"]),
                received_at=record.get("receivedAt", ""),
            )
            for key in keys:
                self._by_post.setdefault(key, []).append(comment)

    def __bool__(self):
        return bool(self._by_post)

    def for_row(self, row):
        """The comments under this report row's post, oldest first."""
        found = {}
        for key in row_post_keys(self.platform, row):
            for comment in self._by_post.get(key, ()):
                found.setdefault(comment.id, comment)
        return sorted(found.values(), key=lambda comment: (comment.received_at, comment.id))


def report_index(platform, base_dir=None):
    """The comment index for partner reports, or None when the feature is off or nothing matches a post."""
    if ACTIVE is None or server_mode.ACTIVE is None:
        return None
    key = link_key()
    if key is None:
        return None
    origin = server_mode.ACTIVE.public_origin
    records = [record for record in load_state(base_dir)["comments"].values() if isinstance(record, dict) and "id" in record]
    index = CommentIndex(platform, records, lambda comment_id: public_comment_url(comment_id, key, origin))
    return index or None


async def fresh_report_index(platform):
    """report_index after a short read when the stored list is older than EXPORT_FRESH_SECONDS. A slow or
    failing Riviu Data never fails the export: it then uses the list it has."""
    if ACTIVE is None:
        return None
    synced = _parse_time(load_state().get("syncedAt") or "")
    age = (datetime.now().astimezone() - synced).total_seconds() if synced else None
    if age is None or age > EXPORT_FRESH_SECONDS:
        try:
            await asyncio.wait_for(asyncio.to_thread(sync), EXPORT_SYNC_WAIT_SECONDS)
        except (asyncio.TimeoutError, CommentsUnavailable, OSError) as error:
            LOGGER.warning("Comment Manager: xuất báo cáo với danh sách comment đã lưu (%s)", error or type(error).__name__)
    return report_index(platform)


# --- Periodic read --------------------------------------------------------------------

_LOOP_TASK = None


async def run_forever(sleep=asyncio.sleep):
    while True:
        try:
            changed = await asyncio.to_thread(sync)
            if changed:
                LOGGER.info("Comment Manager: %s comment mới hoặc đổi từ Riviu Data", changed)
        except (CommentsUnavailable, OSError) as error:
            LOGGER.warning("Comment Manager: chưa đọc được danh sách từ Riviu Data: %s", error)
        await sleep(SYNC_SECONDS)


def start():
    global _LOOP_TASK
    if ACTIVE is None or server_mode.ACTIVE is None or _LOOP_TASK is not None:
        return
    _LOOP_TASK = asyncio.create_task(run_forever())


async def stop():
    global _LOOP_TASK
    task, _LOOP_TASK = _LOOP_TASK, None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
