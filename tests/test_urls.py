import pytest

from app.services.urls import InvalidLinkURL, normalize_url


@pytest.mark.parametrize(
    ("value", "url", "domain"),
    [
        (" HTTPS://Example.COM:443 ", "https://example.com/", "example.com"),
        ("HTTP://example.com:80/a", "http://example.com/a", "example.com"),
        ("https://example.com:8443/p/", "https://example.com:8443/p/", "example.com"),
        ("https://faß.de/", "https://xn--fa-hia.de/", "xn--fa-hia.de"),
        ("http://[2001:0db8::1]:80", "http://[2001:db8::1]/", "2001:db8::1"),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080/", "127.0.0.1"),
        (
            "https://example.com/A%2Fb?tag=b&UtM_Source=test&tag=a&x=%2B+y&utm_id=0#Intro",
            "https://example.com/A%2Fb?tag=b&tag=a&x=%2B+y#Intro",
            "example.com",
        ),
        (
            "https://example.com/?utm_source=x&X-Amz-Signature=abc&x=1",
            "https://example.com/?utm_source=x&X-Amz-Signature=abc&x=1",
            "example.com",
        ),
        ("https://example.com?utm_campaign=x", "https://example.com/", "example.com"),
        ("https://example.com?", "https://example.com/?", "example.com"),
    ],
)
def test_normalizes_without_rewriting_functional_data(value, url, domain):
    normalized = normalize_url(value)
    assert (normalized.url, normalized.domain) == (url, domain)
    assert normalize_url(normalized.url) == normalized


@pytest.mark.parametrize(
    "value",
    [
        "",
        "example.com",
        "javascript:alert(1)",
        "https:///article",
        "https://user:pass@example.com",
        "https://exa\nmple.com",
        "https://example.com/a b",
        "https://example.com\\a",
        "https://example.com/%q0",
        "https://example.com:",
        "https://example.com:99999",
        "https://[2001:db8::1]invalid",
        "https://example.com/" + "é" * 1025,
    ],
)
def test_rejects_invalid_urls(value):
    with pytest.raises(InvalidLinkURL):
        normalize_url(value)
