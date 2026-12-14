"""Same-app OCR reuse is opt-in, bounded, and strictly user scoped."""
from hashlib import sha256

from PIL import Image, ImageDraw

from apps.deskpet.backend import notice_documents as doc
from apps.deskpet.backend.notice_document_service import PageCache


def test_pixel_cache_separates_users_pixels_and_sessions():
    app = PageCache()
    cache = app.pixels
    with Image.new("RGB", (410, 105), "white") as page:
        ImageDraw.Draw(page).text((14, 12), "Submit notes", fill="black", font_size=50)
        key = (page.mode, page.size, sha256(page.tobytes()).digest())
        lines, warning = doc._DocumentOcr(cache, "one").recognize(page)
        assert not warning and "submit" in " ".join(lines).lower()
        assert cache.get("one", key) == lines
        assert cache.get("two", key) is None
        assert PageCache().pixels.get("one", key) is None
        assert cache.get("one", ("RGBA", *key[1:])) is None
        assert cache.get("one", ("RGB", (105, 410), key[2])) is None
        page.putpixel((0, 0), (255, 255, 254))
        assert cache.get("one", (page.mode, page.size, sha256(page.tobytes()).digest())) is None
        cache.ttl = 0
        assert cache.get("one", key) is None


def test_cache_memory_bounds_and_empty_results():
    cache = PageCache().pixels
    key = ("RGB", (1, 1), b"one")
    cache.put("one", key, ())
    assert cache.get("one", key) is None
    cache.put("one", key, ("x" * (cache.max_chars + 1),))
    assert cache.get("one", key) is None
    cache.put("", key, ("hello",))
    assert cache.get("", key) is None
    cache.put("one", key, ("first",))
    for i in range(cache.limit):
        cache.put("one", ("RGB", (1, 1), str(i).encode()), ("next",))
    assert cache.get("one", key) is None
