import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.config import Settings
from app.database import Database
from app.media import MediaStore, MediaValidationError
from app.repositories import AgentRepository


def image_bytes(format_name: str, color=(210, 80, 120)) -> bytes:
    stream = io.BytesIO()
    Image.new("RGB", (12, 12), color).save(stream, format=format_name)
    return stream.getvalue()


class MediaStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.settings = Settings.from_env(self.root)
        self.database = Database(self.settings.database_path)
        self.database.initialize()
        self.repo = AgentRepository(self.database)
        self.session = self.repo.create_session("媒体")
        self.store = MediaStore(self.settings, self.repo)

    def tearDown(self):
        self.temp_dir.cleanup()

    def asset_count(self) -> int:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM assets WHERE session_id = ?", (self.session.id,)
            ).fetchone()[0]

    def test_accepts_png_jpeg_and_webp_with_opaque_names(self):
        cases = (
            ("product.png", "image/png", "PNG"),
            ("product.jpg", "image/jpeg", "JPEG"),
            ("product.webp", "image/webp", "WEBP"),
        )
        for filename, media_type, format_name in cases:
            with self.subTest(media_type=media_type):
                asset = self.store.save_upload(
                    self.session.id, filename, media_type, io.BytesIO(image_bytes(format_name))
                )
                saved = self.store.resolve_registered(asset.opaque_name)
                self.assertTrue(saved.is_file())
                self.assertEqual(asset.media_type, media_type)
                self.assertNotIn("product", asset.opaque_name)

    def test_rejects_empty_mismatched_and_undecodable_uploads_without_rows(self):
        invalid = (
            ("empty.png", "image/png", b""),
            ("wrong.jpg", "image/jpeg", image_bytes("PNG")),
            ("broken.png", "image/png", b"not-an-image"),
            ("wrong.gif", "image/gif", image_bytes("PNG")),
        )
        for filename, media_type, payload in invalid:
            with self.subTest(filename=filename):
                with self.assertRaises(MediaValidationError):
                    self.store.save_upload(
                        self.session.id, filename, media_type, io.BytesIO(payload)
                    )
        self.assertEqual(self.asset_count(), 0)
        self.assertEqual(list(self.settings.data_dir.glob("*.*")), [self.settings.database_path])

    def test_accepts_exact_limit_and_rejects_one_byte_over_limit(self):
        png = image_bytes("PNG")
        exact = png + (b"\0" * (self.settings.max_upload_bytes - len(png)))
        over = exact + b"x"

        accepted = self.store.save_upload(
            self.session.id, "limit.png", "image/png", io.BytesIO(exact)
        )
        self.assertEqual(accepted.size_bytes, self.settings.max_upload_bytes)
        with self.assertRaises(MediaValidationError):
            self.store.save_upload(
                self.session.id, "over.png", "image/png", io.BytesIO(over)
            )
        self.assertEqual(self.asset_count(), 1)

    def test_hostile_original_name_never_controls_storage_path(self):
        asset = self.store.save_upload(
            self.session.id,
            "../../Windows/System32/evil.png",
            "image/png",
            io.BytesIO(image_bytes("PNG")),
        )
        path = self.store.resolve_registered(asset.opaque_name)
        self.assertEqual(path.parent, self.store.media_dir)
        self.assertEqual(asset.original_name, "evil.png")

    def test_resolution_rejects_unknown_ids_and_path_traversal(self):
        with self.assertRaises(KeyError):
            self.store.resolve_registered("unknown.png")
        with self.assertRaises(MediaValidationError):
            self.store.resolve_registered("../secret.png")
        with self.assertRaises(MediaValidationError):
            self.store.resolve_registered("folder/secret.png")

    def test_generated_bytes_are_validated_before_registration(self):
        asset = self.store.save_generated(
            self.session.id, image_bytes("PNG"), "image/png"
        )
        self.assertEqual(asset.kind, "GENERATION")
        with self.assertRaises(MediaValidationError):
            self.store.save_generated(self.session.id, b"broken", "image/png")
        self.assertEqual(self.asset_count(), 1)


if __name__ == "__main__":
    unittest.main()
