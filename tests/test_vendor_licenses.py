"""Offline release regressions for actual bundled third-party attributions."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_vendor", ROOT / "scripts/verify_vendor.py")
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)
# Anthropic and Google logo files that are no longer shipped (the panel draws lettermarks).
REMOVED_LOGOS = ("claude", "claudecode", "anthropic", "gemini", "geminicli", "antigravity")


class VendorLicenseTests(unittest.TestCase):
    def fixture(self):
        temporary = tempfile.TemporaryDirectory(prefix="agent-library-vendor-test-")
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name) / "vendor"
        shutil.copytree(VERIFY.VENDOR, target)
        return target

    def test_all_runtime_assets_and_embedded_dependency_notices_are_complete(self):
        self.assertEqual(VERIFY.verify_vendor(), 107)
        metadata = json.loads((VERIFY.VENDOR / "LICENSES.json").read_text())
        embedded = {c["name"]: c for c in metadata if c.get("bundled_in") == "markdown-it.min.js"}
        self.assertEqual(set(embedded), {"mdurl", "uc.micro", "entities", "linkify-it", "punycode.js"})
        self.assertEqual(embedded["entities"]["license"], "BSD-2-Clause")
        self.assertTrue(all(c["bundle_provenance"]["matched_bundled_sources"] for c in embedded.values()))

    def test_font_notice_is_separate_from_code_mit_and_retains_all_reserved_names(self):
        metadata = json.loads((VERIFY.VENDOR / "LICENSES.json").read_text())
        fonts = next(c for c in metadata if c["name"] == "KaTeX mathematical fonts")
        self.assertEqual(fonts["license"], "OFL-1.1")
        text = (VERIFY.VENDOR / "katex-fonts.LICENSE-OFL").read_text()
        self.assertIn("SIL OPEN FONT LICENSE Version 1.1", text)
        for source in fonts["provenance"]["font_name_records"].values():
            name = source.split("with Reserved Font Name ", 1)[1].split(".", 1)[0]
            self.assertIn(name, text)

    def test_missing_transitive_notice_fails(self):
        vendor = self.fixture()
        (vendor / "entities.LICENSE").unlink()
        with self.assertRaises(OSError):
            VERIFY.verify_vendor(vendor)

    def test_unknown_file_is_not_silently_bundled(self):
        vendor = self.fixture()
        (vendor / "unlisted.txt").write_text("Fictional unreviewed asset")
        with self.assertRaisesRegex(ValueError, "Unlisted vendor asset"):
            VERIFY.verify_vendor(vendor)

    def test_font_cannot_be_incorrectly_relabelled_mit(self):
        vendor = self.fixture()
        path = vendor / "LICENSES.json"
        metadata = json.loads(path.read_text())
        next(c for c in metadata if c["name"] == "KaTeX mathematical fonts")["license"] = "MIT"
        path.write_text(json.dumps(metadata))
        with self.assertRaisesRegex(ValueError, "OFL-1.1"):
            VERIFY.verify_vendor(vendor)

    def test_icon_set_is_complete_and_licensed(self):
        metadata = json.loads((VERIFY.VENDOR / "VERSIONS.json").read_text())
        icons = next(c for c in metadata if c["name"] == "@lobehub/icons-static-svg")
        self.assertEqual((icons["version"], icons["license"]), ("1.107.0", "MIT"))
        names = sorted(e["file"] for e in icons["files"] if e["file"].endswith(".svg"))
        self.assertEqual(len(names), 29)
        self.assertTrue(all(n.startswith("icons/") for n in names))
        self.assertEqual(sorted("icons/" + p.name for p in (VERIFY.VENDOR / "icons").glob("*.svg")), names)
        for key in REMOVED_LOGOS:  # shown as the panel's own lettermarks instead
            self.assertNotIn("icons/" + key + ".svg", names)
        self.assertIn("lobe-icons.LICENSE", VERIFY.REQUIRED_LICENSES)
        self.assertIn("MIT License", (VERIFY.VENDOR / "lobe-icons.LICENSE").read_text())

    def test_changed_icon_byte_fails(self):
        vendor = self.fixture()
        path = vendor / "icons" / "codex.svg"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            VERIFY.verify_vendor(vendor)

    def test_removed_logo_file_that_comes_back_unlisted_fails(self):
        for key in REMOVED_LOGOS:
            with self.subTest(key):
                vendor = self.fixture()
                (vendor / "icons" / (key + ".svg")).write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
                with self.assertRaisesRegex(ValueError, "Unlisted vendor asset: icons/" + key + ".svg"):
                    VERIFY.verify_vendor(vendor)

    def test_missing_icon_license_fails(self):
        vendor = self.fixture()
        (vendor / "lobe-icons.LICENSE").unlink()
        with self.assertRaises(OSError):
            VERIFY.verify_vendor(vendor)

    def test_unsafe_svg_content_fails_even_with_matching_manifest(self):
        bad = {
            "script": b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
            "remote href": b"<svg xmlns='http://www.w3.org/2000/svg'><use href=\"https://example.invalid/a.svg#x\"/></svg>",
            "remote xlink": b"<svg xmlns='http://www.w3.org/2000/svg'><image xlink:href=\"http://example.invalid/a.png\"/></svg>",
            "foreignObject": b"<svg xmlns='http://www.w3.org/2000/svg'><foreignObject><p>x</p></foreignObject></svg>",
        }
        for label, content in bad.items():
            with self.subTest(label):
                vendor = self.fixture()
                (vendor / "icons" / "codex.svg").write_bytes(content)
                path = vendor / "VERSIONS.json"
                metadata = json.loads(path.read_text())
                entry = next(e for c in metadata for e in c["files"] if e["file"] == "icons/codex.svg")
                entry["bytes"] = len(content)
                entry["sha256"] = hashlib.sha256(content).hexdigest()
                path.write_text(json.dumps(metadata))
                with self.assertRaisesRegex(ValueError, "Unsafe SVG"):
                    VERIFY.verify_vendor(vendor)


if __name__ == "__main__":
    unittest.main()
