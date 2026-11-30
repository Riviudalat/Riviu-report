"""Public pages of the comments Riviu Manager posted (riviu.manager_comments), linked from partner reports.

GET /comment/<key>                   the comment: its screenshots, its own link and the post it is under
GET /comment/<key>/anh/<image id>    one screenshot (1280 px), read from Riviu Data when asked

<key> is `<comment id>-<signature>` (manager_comments.comment_token): only links this server wrote into a
report open; any other key, and every request while the feature is off, answers 404. Anyone holding a
link opens it without logging in (security.viewer_request_allowed): the owner decided on 27/11/2026 that
these links are for people outside the company. The screenshots are read live, so a screenshot the
Manager sends after the export still shows.
"""

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import Response

from riviu import manager_comments
from riviu.api.pages import templates


router = APIRouter()
NETWORK_LABELS = {"threads": "Threads", "tiktok": "TikTok"}
PAGE_HEADERS = {"Cache-Control": "private, max-age=60", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer"}
IMAGE_HEADERS = {
    "Cache-Control": "public, max-age=86400", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff",
    "Content-Disposition": "inline",
}
NOT_FOUND = "Không tìm thấy comment này. Kiểm tra lại link trong file báo cáo."
UNAVAILABLE = "Tạm thời chưa tải được comment. Bạn thử mở lại sau ít phút."


def _page(request, status_code, **values):
    return templates.TemplateResponse(
        request=request, name="comment.html", status_code=status_code, headers=PAGE_HEADERS,
        context={"error": "", "images": [], "comment_url": "", "post_url": "", "network": "", **values},
    )


def _comment_id(key):
    return manager_comments.comment_id_from_token(key) if manager_comments.ACTIVE is not None else None


def _stored(comment_id):
    record = manager_comments.load_state()["comments"].get(str(comment_id))
    return record if isinstance(record, dict) else {}


@router.get("/comment/{key}")
async def comment_page(request: Request, key: str):
    comment_id = _comment_id(key)
    if comment_id is None:
        return _page(request, 404, error=NOT_FOUND)
    try:
        detail = await asyncio.to_thread(manager_comments.comment_detail, comment_id)
    except manager_comments.CommentsUnavailable:
        return _page(request, 503, error=UNAVAILABLE)
    if detail is None:
        return _page(request, 404, error=NOT_FOUND)
    stored = _stored(comment_id)
    images = [
        {"src": f"/comment/{key}/anh/{image['id']}", "width": image.get("width"), "height": image.get("height")}
        for image in detail.get("images", []) if isinstance(image, dict) and isinstance(image.get("id"), int)
    ]
    network = detail.get("network") or stored.get("network") or ""
    return _page(
        request, 200, images=images, network=NETWORK_LABELS.get(network, ""),
        comment_url=_safe_link(detail.get("comment_url") or stored.get("commentUrl")),
        post_url=_safe_link(detail.get("post_url") or stored.get("postUrl")),
    )


def _safe_link(value):
    text = str(value or "").strip()
    return text if text.startswith("https://") else ""


@router.get("/comment/{key}/anh/{image_id}")
async def comment_image(key: str, image_id: int):
    comment_id = _comment_id(key)
    if comment_id is None:
        return Response(status_code=404)
    try:
        found = await asyncio.to_thread(manager_comments.comment_image, comment_id, image_id)
    except manager_comments.CommentsUnavailable:
        return Response(status_code=503, headers={"Retry-After": "60"})
    if found is None:
        return Response(status_code=404)
    content, content_type = found
    return Response(content=content, media_type=content_type, headers=IMAGE_HEADERS)
