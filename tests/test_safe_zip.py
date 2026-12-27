"""Pruebas de las restricciones de seguridad al extraer ZIP."""

from __future__ import annotations

import io
import os
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import safe_zip


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class TestSafeZip(unittest.TestCase):
    def test_extracts_single_top_level_folder(self):
        data = _zip_bytes(
            {
                "libro/cap1.html": b"<h1>Cap</h1>",
                "libro/image/a.png": b"PNG",
            }
        )
        root, temp_root = safe_zip.extract_zip_bytes(data)
        try:
            self.assertEqual(root.name, "libro")
            self.assertTrue((root / "cap1.html").is_file())
            self.assertTrue((temp_root / "libro" / "image" / "a.png").is_file())
        finally:
            safe_zip.cleanup_temp_root(temp_root)

    def test_rejects_path_traversal(self):
        data = _zip_bytes({"../fuera.txt": b"no"})
        with self.assertRaises(safe_zip.SafeZipError):
            safe_zip.extract_zip_bytes(data)

    def test_rejects_absolute_path(self):
        absolute = (Path(tempfile.gettempdir()) / "fuera.txt").as_posix()
        data = _zip_bytes({absolute: b"no"})
        with self.assertRaises(safe_zip.SafeZipError):
            safe_zip.extract_zip_bytes(data)

    def test_rejects_symlink(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("enlace")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
        with self.assertRaises(safe_zip.SafeZipError):
            safe_zip.extract_zip_bytes(buffer.getvalue())

    def test_rejects_too_many_files(self):
        data = _zip_bytes({"a.txt": b"a", "b.txt": b"b"})
        with mock.patch.object(safe_zip, "MAX_FILES", 1):
            with self.assertRaises(safe_zip.SafeZipError):
                safe_zip.extract_zip_bytes(data)

    def test_rejects_total_size(self):
        data = _zip_bytes({"a.txt": b"12345", "b.txt": b"67890"})
        with mock.patch.object(safe_zip, "MAX_TOTAL_BYTES", 8):
            with self.assertRaises(safe_zip.SafeZipError):
                safe_zip.extract_zip_bytes(data)

    def test_rejects_oversized_member(self):
        data = _zip_bytes({"grande.txt": b"123456"})
        with mock.patch.object(safe_zip, "MAX_MEMBER_BYTES", 3):
            with self.assertRaises(safe_zip.SafeZipError):
                safe_zip.extract_zip_bytes(data)

    def test_temp_directory_is_removed_on_error(self):
        created: list[Path] = []
        original = tempfile.mkdtemp

        def recording_mkdtemp(*args, **kwargs):
            path = original(*args, **kwargs)
            created.append(Path(path))
            return path

        data = _zip_bytes({"../fuera.txt": b"no"})
        with mock.patch.object(safe_zip.tempfile, "mkdtemp", recording_mkdtemp):
            with self.assertRaises(safe_zip.SafeZipError):
                safe_zip.extract_zip_bytes(data)
        self.assertTrue(created)
        self.assertFalse(created[0].exists())

    def test_cleanup_removes_temp_file(self):
        fd, name = tempfile.mkstemp(suffix=".epub")
        os.close(fd)
        path = Path(name)
        self.assertTrue(path.exists())
        safe_zip.cleanup_temp_root(path)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
