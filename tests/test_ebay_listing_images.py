import io

import pytest
from PIL import Image

from projects.seller_workspace.services.ebay.listing import images as images_module
from projects.seller_workspace.services.ebay.listing.images import (
    MAX_IMAGE_BYTES,
    PreparedImageSet,
    _bounded_image_size,
    download_and_hash_image,
    get_or_upload_ebay_image,
    get_or_upload_ebay_images,
    normalize_source_image_url,
    prepare_approved_images,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


def image_bytes(colour="red", size=(40, 30), image_format="PNG"):
    output = io.BytesIO()
    Image.new("RGB", size, colour).save(output, format=image_format)
    return output.getvalue()


class Response:
    def __init__(self, content, *, url="https://images.example/image.png", status_code=200, headers=None):
        self.content = content
        self.url = url
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "image/png", "Content-Length": str(len(content))}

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


def test_amazon_resize_variants_normalize_to_original_media_url():
    expected = "https://m.media-amazon.com/images/I/71DGDQD7q9L.jpg"

    assert normalize_source_image_url("https://m.media-amazon.com/images/I/71DGDQD7q9L._AC_SY355_.jpg") == expected
    assert (
        normalize_source_image_url("https://m.media-amazon.com/images/I/71DGDQD7q9L._AC_SX300_SY300_QL70_ML2_.jpg")
        == expected
    )
    assert normalize_source_image_url("https://images.example/image.jpg") == "https://images.example/image.jpg"


def test_download_hashes_and_inspects_real_image_content():
    content = image_bytes(size=(120, 80))
    session = Session([Response(content)])

    result = download_and_hash_image("https://images.example/image.png", session)

    assert result.mime_type == "image/png"
    assert (result.width, result.height) == (120, 80)
    assert result.byte_count == len(result.content)
    assert result.byte_count > 0
    assert len(result.sha256) == 64
    assert session.calls[0][1]["stream"] is True
    with Image.open(io.BytesIO(result.content)) as cleaned:
        assert cleaned.info.get("exif") is None
        assert cleaned.info.get("icc_profile") is None


def test_download_reencodes_jpeg_without_source_metadata():
    source = io.BytesIO()
    exif = Image.Exif()
    exif[0x010E] = "private source description"
    Image.new("RGB", (60, 40), "green").save(source, format="JPEG", exif=exif)

    result = download_and_hash_image(
        "https://images.example/source.jpg",
        Session([Response(source.getvalue(), headers={"Content-Type": "image/jpeg"})]),
    )

    assert result.mime_type == "image/jpeg"
    assert result.content != source.getvalue()
    with Image.open(io.BytesIO(result.content)) as cleaned:
        assert not cleaned.getexif()


def test_oversized_image_is_proportionally_downscaled_before_upload(monkeypatch):
    monkeypatch.setattr(images_module, "MAX_IMAGE_DIMENSION_SUM", 100)
    content = image_bytes(size=(80, 40), image_format="JPEG")

    result = download_and_hash_image(
        "https://images.example/oversized.jpg",
        Session([Response(content, headers={"Content-Type": "image/jpeg"})]),
    )

    assert result.width + result.height <= 100
    assert result.width < 80
    assert result.height < 40
    assert result.width / result.height == pytest.approx(2.0, rel=0.03)
    with Image.open(io.BytesIO(result.content)) as cleaned:
        assert cleaned.size == (result.width, result.height)


def test_real_vevor_oversize_dimensions_fit_ebay_limit_deterministically():
    first = _bounded_image_size(10_816, 7_744)
    second = _bounded_image_size(10_816, 7_744)

    assert first == second
    assert sum(first) <= 15_000
    assert first[0] / first[1] == pytest.approx(10_816 / 7_744, rel=0.001)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (Response(b"not-image"), "not a valid image"),
        (Response(b"x", headers={"Content-Type": "text/html"}), "Content-Type"),
        (
            Response(b"x", headers={"Content-Type": "image/jpeg", "Content-Length": str(MAX_IMAGE_BYTES + 1)}),
            "exceeds",
        ),
        (Response(image_bytes(), url="http://images.example/image.png"), "absolute HTTPS"),
    ],
)
def test_download_rejects_invalid_or_oversized_responses(response, message):
    with pytest.raises(ListingContractError, match=message):
        download_and_hash_image("https://images.example/image.png", Session([response]))


def test_prepare_images_preserves_order_and_omits_url_and_binary_duplicates():
    red = image_bytes("red")
    blue = image_bytes("blue")
    urls = [
        "https://m.media-amazon.com/images/I/main._AC_SY355_.jpg",
        "https://m.media-amazon.com/images/I/main._AC_SX679_.jpg",
        "https://images.example/red-copy.png",
        "https://images.example/blue.png",
    ]
    session = Session(
        [
            Response(red, url="https://m.media-amazon.com/images/I/main.jpg"),
            Response(red, url="https://images.example/red-copy.png"),
            Response(blue, url="https://images.example/blue.png"),
        ]
    )

    prepared = prepare_approved_images(urls, session)

    assert [image.source_url for image in prepared.images] == [urls[0], urls[3]]
    assert prepared.omitted_duplicate_urls == (urls[1], urls[2])
    assert [call[0] for call in session.calls] == [
        "https://m.media-amazon.com/images/I/main.jpg",
        urls[2],
        urls[3],
    ]


def test_upload_requires_rights_and_reuses_seller_hash_cache():
    source_image = download_and_hash_image(
        "https://images.example/image.png",
        Session([Response(image_bytes())]),
    )

    class Repository:
        def __init__(self):
            self.cached = None
            self.saved = []

        def get_reusable(self, account_id, source_sha256, now):
            return self.cached

        def save(self, account_id, source_sha256, source_url, uploaded):
            self.saved.append((account_id, source_sha256, source_url, uploaded))
            return "saved"

    class Client:
        def __init__(self):
            self.files = []

        def create_image_from_file(self, content, *, filename, mime_type):
            self.files.append((content, filename, mime_type))
            return "uploaded"

    repository = Repository()
    client = Client()
    with pytest.raises(ListingContractError, match="rights"):
        get_or_upload_ebay_image(1, source_image, client, repository, rights_confirmed=False, now=100)
    assert client.files == []

    assert get_or_upload_ebay_image(1, source_image, client, repository, rights_confirmed=True, now=100) == "saved"
    assert client.files == [(source_image.content, source_image.upload_filename, source_image.mime_type)]
    repository.cached = "cached"
    assert get_or_upload_ebay_image(1, source_image, client, repository, rights_confirmed=True, now=100) == "cached"
    assert len(client.files) == 1


def test_batch_upload_preserves_the_prepared_order():
    first = download_and_hash_image(
        "https://images.example/first.png",
        Session([Response(image_bytes("red"), url="https://images.example/first.png")]),
    )
    second = download_and_hash_image(
        "https://images.example/second.png",
        Session([Response(image_bytes("blue"), url="https://images.example/second.png")]),
    )

    class Repository:
        def get_reusable(self, account_id, source_sha256, now):
            return None

        def save(self, account_id, source_sha256, source_url, uploaded):
            return uploaded

    class Client:
        def create_image_from_file(self, content, *, filename, mime_type):
            return f"ebay:{filename}"

    prepared = PreparedImageSet((first, second), ())
    results = get_or_upload_ebay_images(
        1,
        prepared,
        Client(),
        Repository(),
        rights_confirmed=True,
        now=100,
    )

    assert results == (
        f"ebay:{first.upload_filename}",
        f"ebay:{second.upload_filename}",
    )
