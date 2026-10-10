import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.source_videos import (
    is_listing_description_video_url,
    is_usable_source_video_url,
)
from projects.seller_workspace.services.ebay.listing.videos import download_and_hash_video, get_or_upload_source_videos
from projects.seller_workspace.services.ebay.media_client import EbayMediaVideo


MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
MP4_URL = "https://vevor-bmp-prm.vevor.com/product/ABC/small/clip.mp4"


class Response:
    def __init__(self, content, *, url=MP4_URL, status_code=200, headers=None):
        self.content = content
        self.url = url
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "video/mp4", "Content-Length": str(len(content))}

    def iter_content(self, chunk_size):
        for index in range(0, len(self.content), chunk_size):
            yield self.content[index : index + chunk_size]


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def test_download_rejects_non_mp4_and_html_error_pages():
    with pytest.raises(ListingContractError, match="HTTPS MP4"):
        download_and_hash_video("https://m.media-amazon.com/images/S/video/main.m3u8", Session([]))

    with pytest.raises(ListingContractError, match="not a valid MP4"):
        download_and_hash_video(MP4_URL, Session([Response(b"<html>not a video</html>")]))


def test_upload_reuses_cache_and_skips_hls(monkeypatch):
    saved = []

    class Repository:
        def get_reusable(self, account_id, source_sha256, now):
            return None

        def save(self, account_id, source_sha256, source_url, uploaded, now=None):
            saved.append((account_id, source_sha256, source_url, uploaded))
            return uploaded

    class Client:
        def create_video_from_file(self, content, *, title):
            assert content == MP4_BYTES
            assert title == "VEVOR Sprayer"
            return EbayMediaVideo("vid-9", "PROCESSING", "2030-01-01T00:00:00Z")

    result = get_or_upload_source_videos(
        1,
        ("https://m.media-amazon.com/images/S/video/main.m3u8", MP4_URL),
        Client(),
        Repository(),
        title="VEVOR Sprayer",
        rights_confirmed=True,
        now=100,
        http=Session([Response(MP4_BYTES)]),
    )

    assert result == ("vid-9",)
    assert saved[0][0] == 1
    assert saved[0][3].video_id == "vid-9"


def test_vevor_video_download_sends_a_product_referer():
    session = Session([Response(MP4_BYTES)])
    download_and_hash_video(MP4_URL, session)
    _url, kwargs = session.calls[0]
    headers = kwargs["headers"]
    assert headers["Referer"] == "https://www.vevor.de/"
    assert headers["Origin"] == "https://www.vevor.de"

    product = Session([Response(MP4_BYTES)])
    download_and_hash_video(
        MP4_URL,
        product,
        page_url="https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206?utm=1",
    )
    headers = product.calls[0][1]["headers"]
    assert headers["Referer"] == (
        "https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206"
    )
    assert headers["Origin"] == "https://www.vevor.de"


def test_upload_requires_rights_and_does_not_block_on_download_failure():
    class Repository:
        def get_reusable(self, *args, **kwargs):
            raise AssertionError("should not consult cache")

    with pytest.raises(ListingContractError, match="rights"):
        get_or_upload_source_videos(
            1, (MP4_URL,), object(), Repository(), title="x", rights_confirmed=False
        )

    notes = []
    assert get_or_upload_source_videos(
        1,
        (MP4_URL,),
        object(),
        Repository(),
        title="x",
        rights_confirmed=True,
        http=Session([Response(b"not-mp4")]),
        warnings=notes,
    ) == ()
    assert notes and "not a valid MP4" in notes[0]


def test_review_and_storefront_mp4s_are_not_listing_description_videos():
    review = (
        "https://www.vevor.fr/ponceuse-girafe-electrique-c_11011/"
        "upload/vevor/review_video/20221122/A01.mp4"
    )

    assert is_usable_source_video_url(review) is False
    assert is_listing_description_video_url(review) is False
    assert is_listing_description_video_url(MP4_URL) is True
    assert is_usable_source_video_url(MP4_URL) is True
