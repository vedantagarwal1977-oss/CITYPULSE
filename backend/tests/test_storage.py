"""Tests for safe, content-validated image uploads."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .helpers import TEMP_DIR
from app.services import storage
from app.services.errors import ValidationError


class UploadStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.upload_dir = Path(tempfile.mkdtemp(prefix="uploads-", dir=TEMP_DIR))
        self.directory_patch = patch.object(storage, "UPLOAD_DIR", self.upload_dir)
        self.directory_patch.start()
        self.addCleanup(self.directory_patch.stop)

    @staticmethod
    def upload(content_type: str | None, payload: bytes, filename: str = "evidence.jpg"):
        return SimpleNamespace(
            filename=filename,
            content_type=content_type,
            file=io.BytesIO(payload),
        )

    def test_rejects_svg_and_content_type_without_a_signature(self) -> None:
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'

        with self.assertRaises(ValidationError):
            storage.save_upload(self.upload("image/svg+xml", svg, "evidence.svg"))
        with self.assertRaises(ValidationError):
            storage.save_upload(self.upload("image/png", svg, "evidence.png"))
        with self.assertRaises(ValidationError):
            storage.save_upload(self.upload(None, b"\xff\xd8\xff"))

        self.assertEqual(list(self.upload_dir.iterdir()), [])

    def test_saves_valid_jpeg_using_server_selected_extension(self) -> None:
        url = storage.save_upload(self.upload("image/jpeg", b"\xff\xd8\xffjpeg-data", "evidence.svg"))

        saved_path = self.upload_dir / Path(url).name
        self.assertTrue(url.startswith("/uploads/"))
        self.assertEqual(saved_path.suffix, ".jpg")
        self.assertEqual(saved_path.read_bytes(), b"\xff\xd8\xffjpeg-data")

    def test_accepts_supported_raster_signatures(self) -> None:
        fixtures = (
            ("image/png", b"\x89PNG\r\n\x1a\npng-data", ".png"),
            ("image/webp", b"RIFF\x00\x00\x00\x00WEBPwebp-data", ".webp"),
            ("image/gif", b"GIF89agif-data", ".gif"),
            ("image/heic", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", ".heic"),
            ("image/heif", b"\x00\x00\x00\x18ftypmif1\x00\x00\x00\x00", ".heif"),
        )

        for content_type, payload, suffix in fixtures:
            with self.subTest(content_type=content_type):
                url = storage.save_upload(self.upload(content_type, payload))
                self.assertEqual((self.upload_dir / Path(url).name).suffix, suffix)
