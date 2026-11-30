"""Riviu Manager comments in partner reports (riviu/manager_comments.py, riviu/api/comments.py).

Riviu Data is faked: a session object answers the feed and the detail calls. Synthetic links and
tokens only.
"""

import io
import json
import os
from datetime import datetime

import openpyxl
import pytest

from riviu import manager_comments, server_mode
from riviu.api import riviu_data
from riviu.reports import build_export_payload_from_rows
from riviu.workbook.report_rows import SheetReportRows

from test_server_mode import PUBLIC, server  # noqa: F401  (fixture)


TOKEN = "rd_" + "t" * 40
CONFIG = manager_comments.CommentsConfig(api_url="https://data.example", token=TOKEN)
KEY = b"k" * 32


class FakeResponse:
    def __init__(self, status, body=None, content=b"", content_type="application/json"):
        self.status_code = status
        self._body = body
        self.content = content
        self.headers = {"Content-Type": content_type}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        return self.responses.pop(0)


def item(comment_id, updated, *, post_url="https://www.threads.com/@kenh.a/post/DPost1", images=1, comment_url=None):
    return {
        "id": comment_id, "source_id": f"pc2:{comment_id}", "network": "threads",
        "comment_url": comment_url or f"https://www.threads.com/@acc{comment_id}/post/DReply{comment_id}",
        "post_url": post_url, "received_at": updated, "updated_at": updated,
        "view_url": f"https://data.example/binh-luan/{comment_id}",
        "images": [{"id": comment_id * 100 + n, "download_url": "https://data.example/img/x"} for n in range(images)],
    }


def test_sync_reads_every_page_then_continues_from_the_newest_change(tmp_path):
    first = FakeSession(
        FakeResponse(200, {"items": [item(1, "2026-11-28T10:00:00+07:00", images=0)], "next": "c1"}),
        FakeResponse(200, {"items": [item(2, "2026-11-28T10:05:00+07:00")], "next": None}),
    )
    assert manager_comments.sync(CONFIG, session=first, base_dir=str(tmp_path)) == 2
    assert first.calls[0]["url"] == "https://data.example/api/v1/manager/comments"
    assert first.calls[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert first.calls[0]["params"] == {"limit": manager_comments.PAGE_LIMIT}
    assert first.calls[1]["params"] == {"limit": manager_comments.PAGE_LIMIT, "cursor": "c1"}

    # The screenshot of comment 1 arrives later: Riviu Data moves it to the end with a new updated_at.
    later = FakeSession(FakeResponse(200, {"items": [
        item(2, "2026-11-28T10:05:00+07:00"), item(1, "2026-11-28T10:07:00+07:00", images=2),
    ], "next": None}))
    assert manager_comments.sync(CONFIG, session=later, base_dir=str(tmp_path)) == 1
    assert later.calls[0]["params"] == {"limit": manager_comments.PAGE_LIMIT, "since": "2026-11-28T10:05:00+07:00"}
    state = json.loads((tmp_path / "data" / "manager_comments.json").read_text(encoding="utf-8"))
    assert state["since"] == "2026-11-28T10:07:00+07:00"
    assert state["comments"]["1"]["imageCount"] == 2
    assert state["comments"]["1"]["postUrl"] == "https://www.threads.com/@kenh.a/post/DPost1"
    assert TOKEN not in json.dumps(state)


def test_a_refused_read_keeps_the_stored_list_and_never_shows_the_token(tmp_path):
    manager_comments.sync(CONFIG, session=FakeSession(FakeResponse(200, {"items": [item(1, "2026-11-28T10:00:00+07:00")], "next": None})), base_dir=str(tmp_path))
    with pytest.raises(manager_comments.CommentsUnavailable) as refused:
        manager_comments.sync(CONFIG, session=FakeSession(FakeResponse(401, {"detail": "bad token"})), base_dir=str(tmp_path))
    assert "401" in str(refused.value) and TOKEN not in str(refused.value) and TOKEN not in repr(CONFIG)
    assert list(manager_comments.load_state(str(tmp_path))["comments"]) == ["1"]


def report_row(link, partners, *, resolved="", channel="kenh"):
    return {
        "sheet_name": "2026-11", "NGÀY AIR": datetime(2026, 11, 20), "TÊN KÊNH": channel, "LINK AIR": link,
        "LƯỢT XEM": 500, "TIM": 10, "BÌNH LUẬN": 2, "LƯỢT LƯU": 1, "REPOST": 1, "CHIA SẺ": 0,
        "Cập nhật lần cuối": "", "partners": partners, "_scanStatus": "Success",
        "_resolvedUrl": resolved, "_resolvedSourceUrl": "",
    }


def record(comment_id, post_url, *, network="", comment_url="https://example.invalid/c", images=1, received="2026-11-20T10:00:00+07:00"):
    return {"id": comment_id, "network": network, "commentUrl": comment_url, "postUrl": post_url,
            "receivedAt": received, "updatedAt": received, "imageCount": images}


def index(platform, *records):
    return manager_comments.CommentIndex(platform, records, lambda comment_id: f"{PUBLIC}/comment/{comment_id}-x")


def test_comments_match_their_post_by_id_whatever_form_the_links_take():
    tiktok = index(
        "tiktok",
        record(1, "https://www.tiktok.com/@old.name/video/7712825738835135751?lang=vi"),
        record(2, "https://vt.tiktok.com/ZSshort1/"),
        record(3, "https://www.threads.com/@x/post/DAbc", network="threads"),  # other platform
        record(4, ""),  # post not known yet
        record(5, "https://www.tiktok.com/@a/video/7712825738835135751", comment_url="", images=0),  # nothing to show
    )
    short_row = report_row("https://vt.tiktok.com/ZSshort9/", ["A"], resolved="https://www.tiktok.com/@a/video/7712825738835135751")
    assert [comment.id for comment in tiktok.for_row(short_row)] == [1]
    assert [comment.id for comment in tiktok.for_row(report_row("https://vt.tiktok.com/ZSshort1", ["A"]))] == [2]
    assert tiktok.for_row(report_row("https://www.tiktok.com/@a/photo/1", ["A"])) == []

    # A Threads post keeps its shortcode when its account is renamed.
    threads = index("threads", record(6, "https://www.threads.net/@ten.cu/post/DgHlV6eF"), record(7, "https://www.threads.com/@b/post/DOther"))
    renamed = report_row("https://www.threads.com/@ten.moi/post/DgHlV6eF", ["A"])
    assert [(comment.id, comment.public_url) for comment in threads.for_row(renamed)] == [(6, f"{PUBLIC}/comment/6-x")]


def sheet(*rows):
    return SheetReportRows(rows=tuple(rows), partners=("Quán A", "Quán B"))


def workbook(content):
    return openpyxl.load_workbook(io.BytesIO(content))


def test_partner_report_gets_a_comment_tab_only_when_its_posts_have_comments():
    post_a = "https://www.threads.com/@kenh.a/post/DPostA"
    rows = sheet(report_row(post_a, ["Quán A"], channel="kenh.a"), report_row("https://www.threads.com/@kenh.b/post/DPostB", ["Quán B"]))
    comments = index(
        "threads",
        record(9, "https://www.threads.com/@kenh.a/post/DPostA/", comment_url="https://www.threads.com/@acc9/post/DReply9", images=2,
               received="2026-11-21T09:00:00+07:00"),
        record(8, post_a, comment_url="", received="2026-11-21T08:00:00+07:00"),
    )
    payload = build_export_payload_from_rows(rows, ["Quán A"], False, 0, "2026-11", "threads", comments=comments)
    wb = workbook(payload["content"])
    assert wb.sheetnames == ["Báo cáo", "Comment"]
    assert "Comment: 2" in wb["Báo cáo"]["A2"].value
    tab = wb["Comment"]
    assert tab["B1"].value == "COMMENT THREADS - ĐỐI TÁC: Quán A"
    assert tab["A2"].value.startswith("Tổng comment: 2 • ")
    assert [cell.value for cell in tab[3]] == ["NGÀY ĐĂNG", "TÊN KÊNH", "LINK BÀI", "LINK COMMENT", "ẢNH CHỤP"]
    # Oldest comment first; the link cells open the post, the comment and the public screenshot page.
    assert [cell.value for cell in tab[4]] == [datetime(2026, 11, 20), "kenh.a", post_a, None, "Xem ảnh"]
    assert tab["E4"].hyperlink.target == f"{PUBLIC}/comment/8-x"
    assert tab["D5"].value == tab["D5"].hyperlink.target == "https://www.threads.com/@acc9/post/DReply9"
    assert tab["C5"].hyperlink.target == post_a and tab["E5"].hyperlink.target == f"{PUBLIC}/comment/9-x"
    assert tab.max_row == 5

    other = build_export_payload_from_rows(rows, ["Quán B"], False, 0, "2026-11", "threads", comments=comments)
    assert workbook(other["content"]).sheetnames == ["Báo cáo"]
    assert "Comment" not in workbook(other["content"])["Báo cáo"]["A2"].value


@pytest.fixture
def comments_on(server, monkeypatch):  # noqa: F811  (pytest fixture)
    monkeypatch.setattr(manager_comments, "ACTIVE", CONFIG)
    monkeypatch.setattr(manager_comments, "_DETAIL_CACHE", {})
    return server


def signed(comment_id):
    return manager_comments.comment_token(comment_id, manager_comments.link_key())


def test_public_comment_page_opens_signed_links_without_login(comments_on, monkeypatch):
    asked = []

    def detail(comment_id, **_kwargs):
        asked.append(comment_id)
        return {"id": comment_id, "network": "threads", "comment_url": "https://www.threads.com/@acc/post/DReply",
                "post_url": "https://www.threads.com/@kenh/post/DPost",
                "images": [{"id": 4890, "width": 720, "height": 1280, "large_url": "https://data.example/img/l"}]}

    monkeypatch.setattr(manager_comments, "comment_detail", detail)
    monkeypatch.setattr(manager_comments, "comment_image", lambda comment_id, image_id: (b"\x89PNG-bytes", "image/png") if image_id == 4890 else None)
    key = signed(41)
    page = comments_on.get(f"/comment/{key}")
    assert page.status_code == 200 and asked == [41]
    assert f'src="/comment/{key}/anh/4890"' in page.text
    assert 'href="https://www.threads.com/@acc/post/DReply"' in page.text and "Mở comment trên Threads" in page.text
    assert 'href="https://www.threads.com/@kenh/post/DPost"' in page.text
    assert page.headers["x-robots-tag"].startswith("noindex")
    image = comments_on.get(f"/comment/{key}/anh/4890")
    assert image.status_code == 200 and image.content == b"\x89PNG-bytes" and image.headers["content-type"] == "image/png"
    assert comments_on.get(f"/comment/{key}/anh/1").status_code == 404

    # A key this server did not sign (another id, or a guessed signature) never reaches Riviu Data.
    forged = f"42-{key.split('-', 1)[1]}"
    assert comments_on.get(f"/comment/{forged}").status_code == 404
    assert comments_on.get(f"/comment/{forged}/anh/4890").status_code == 404
    assert asked == [41]


def test_public_comment_page_says_when_riviu_data_is_down_and_is_off_without_a_token(comments_on, monkeypatch):
    def down(*_args, **_kwargs):
        raise manager_comments.CommentsUnavailable("Riviu Data trả HTTP 502")

    monkeypatch.setattr(manager_comments, "comment_detail", down)
    page = comments_on.get(f"/comment/{signed(41)}")
    assert page.status_code == 503 and "thử mở lại" in page.text
    monkeypatch.setattr(manager_comments, "ACTIVE", None)
    assert comments_on.get(f"/comment/{signed(41)}").status_code == 404


def test_partner_export_route_adds_the_comment_tab_from_the_stored_list(comments_on, monkeypatch):
    post = "https://www.threads.com/@kenh.a/post/DPostA"
    rows = sheet(report_row(post, ["Quán A"]))

    async def source(platform, thang, start, end):
        return rows, "2026-11", {"thang": "2026-11"}

    monkeypatch.setattr(riviu_data, "report_source", source)
    state = {**manager_comments.empty_state(), "syncedAt": datetime.now().astimezone().isoformat(),
             "comments": {"7": record(7, post, network="threads")}}
    path = manager_comments.state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(state, stream)
    monkeypatch.setattr(manager_comments, "sync", lambda *a, **k: pytest.fail("a fresh list is not read again"))

    body = {"platform": "threads", "thang": "2026-11", "applyMinViews": False}
    exported = comments_on.post("/riviu-data/export-report", headers={"Origin": PUBLIC}, json={**body, "partners": ["Quán A"]})
    assert exported.status_code == 200
    tab = workbook(exported.content)["Comment"]
    assert tab["E4"].hyperlink.target == f"{PUBLIC}/comment/{signed(7)}"
    assert server_mode.ACTIVE.public_origin == PUBLIC

    by_poster = comments_on.post("/riviu-data/export-report", headers={"Origin": PUBLIC},
                                 json={**body, "by": "poster", "posters": ["Chưa rõ người đăng"]})
    assert by_poster.status_code == 200 and workbook(by_poster.content).sheetnames == ["Báo cáo"]
