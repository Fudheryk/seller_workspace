import pytest

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.media_client import EbayMediaClient


class Response:
    def __init__(self, status_code=201, payload=None, headers=None):
        self.status_code = status_code
        self.payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def successful_response(image_id="image-1"):
    return Response(
        payload={
            "imageUrl": "https://i.ebayimg.com/images/g/example/s-l1600.jpg",
            "expirationDate": "2030-01-01T00:00:00Z",
        },
        headers={"Location": f"https://apim.ebay.com/commerce/media/v1_beta/image/{image_id}"},
    )


def test_media_client_creates_image_from_https_url():
    session = Session([successful_response()])
    client = EbayMediaClient(lambda force: "token", base_url="https://media.example", session=session)

    image = client.create_image_from_url("https://images.example/main.jpg")

    assert image.image_id == "image-1"
    assert image.image_url.startswith("https://i.ebayimg.com/")
    url, kwargs = session.calls[0]
    assert url == "https://media.example/image/create_image_from_url"
    assert kwargs["json"] == {"imageUrl": "https://images.example/main.jpg"}
    assert kwargs["headers"]["Authorization"] == "Bearer token"


def test_media_client_uploads_cleaned_image_bytes_as_multipart_file():
    session = Session([successful_response("file-image")])
    client = EbayMediaClient(lambda force: "token", base_url="https://media.example", session=session)

    image = client.create_image_from_file(
        b"cleaned-jpeg",
        filename="digest.jpg",
        mime_type="image/jpeg",
    )

    assert image.image_id == "file-image"
    url, kwargs = session.calls[0]
    assert url == "https://media.example/image/create_image_from_file"
    assert kwargs["files"] == {"image": ("digest.jpg", b"cleaned-jpeg", "image/jpeg")}
    assert "Content-Type" not in kwargs["headers"]


def test_media_client_refreshes_once_after_401():
    forced = []
    session = Session([Response(401), successful_response("image-2")])
    client = EbayMediaClient(
        lambda force: forced.append(force) or ("fresh" if force else "cached"),
        base_url="https://media.example",
        session=session,
    )

    assert client.create_image_from_url("https://images.example/main.jpg").image_id == "image-2"
    assert forced == [False, True]


def test_media_client_rejects_error_and_incomplete_success_without_leaking_token():
    error_client = EbayMediaClient(
        lambda force: "secret-token",
        base_url="https://media.example",
        session=Session([Response(403, {"errors": [{"message": "Missing sell.inventory scope"}]})]),
    )
    with pytest.raises(EbayApiError, match="Missing sell.inventory scope") as exc_info:
        error_client.create_image_from_url("https://images.example/main.jpg")
    assert "secret-token" not in str(exc_info.value)

    incomplete = EbayMediaClient(
        lambda force: "token",
        base_url="https://media.example",
        session=Session([Response(201, {"imageUrl": "https://i.ebayimg.com/image.jpg"})]),
    )
    with pytest.raises(EbayApiError, match="incomplete"):
        incomplete.create_image_from_url("https://images.example/main.jpg")


def test_media_client_creates_and_uploads_a_video():
    session = Session(
        [
            Response(201, {"status": "PENDING_UPLOAD"}, {"Location": "https://media.example/video/vid-1"}),
            Response(204),
            Response(200, {"videoId": "vid-1", "status": "PROCESSING", "expirationDate": "2030-01-01T00:00:00Z"}),
        ]
    )
    client = EbayMediaClient(lambda force: "token", base_url="https://media.example", session=session)
    content = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32

    video = client.create_video_from_file(content, title='VEVOR 5" IPS')

    assert video.video_id == "vid-1"
    assert video.status == "PROCESSING"
    assert session.calls[0][0] == "https://media.example/video"
    assert session.calls[0][1]["json"]["title"] == "VEVOR 5 IPS"
    assert session.calls[0][1]["json"]["size"] == len(content)
    assert session.calls[0][1]["json"]["classification"] == ["ITEM"]
    assert session.calls[1][0] == "https://media.example/video/vid-1/upload"
    assert session.calls[1][1]["data"] == content
    assert session.calls[1][1]["headers"]["Content-Type"] == "application/octet-stream"
    assert session.calls[1][1]["headers"]["Content-Length"] == str(len(content))
    assert session.calls[2][0] == "https://media.example/video/vid-1"

