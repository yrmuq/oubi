#!/bin/sh
set -eu

image="${1:?image}"
platform="${2:?platform}"

# A local model directory exercises the real entrypoint without downloading weights.
container=$(docker run --detach --platform "$platform" --user 1000:1000 -e OUBI_MODEL=/opt/oubi "$image")
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT
if ! docker exec -i "$container" python - <<'PY'
import json
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

base = "http://127.0.0.1:8080"
for attempt in range(30):
    try:
        with urlopen(base + "/api/status", timeout=2) as response:
            status = json.load(response)
        if status["model"] == "ready":
            break
    except (OSError, URLError):
        pass
    time.sleep(1)
else:
    raise SystemExit("OUBI-SMOKE-001: Oubi did not start with a ready local model")

assert not status["rocm"]["visible"], "OUBI-SMOKE-002: ROCm devices are visible in the CPU container."
assert status["rocm"]["installed"] == {}, "OUBI-SMOKE-003: Unexpected ROCm packages in a fresh data volume."
assert status["rocm"]["install"]["state"] == "idle", "OUBI-SMOKE-004: The ROCm installer is busy at startup."
assert status["nvidia"]["gpus"] == [], "OUBI-SMOKE-005: NVIDIA devices are visible in the CPU container."
assert status["nvidia"]["installed"] == {}, "OUBI-SMOKE-006: Unexpected NVIDIA packages in a fresh data volume."
assert status["nvidia"]["install"]["state"] == "idle", "OUBI-SMOKE-007: The NVIDIA installer is busy at startup."
assert not status["vault_enabled"], "OUBI-SMOKE-008: Vault controls are active without a vault."

subprocess.run(["id", "-un"], check=True)
subprocess.run(["cryptomator-cli", "--version"], check=True)
mounters = subprocess.check_output(["cryptomator-cli", "list-mounters"], text=True)
assert "org.cryptomator.frontend.fuse.mount.LinuxFuseMountProvider" in mounters, "OUBI-SMOKE-009: Cryptomator has no Linux FUSE provider."
subprocess.run(["fusermount3", "--version"], check=True)
assert "+TPM2" in subprocess.check_output(["systemd-creds", "--version"], text=True), "OUBI-SMOKE-010: The credentials tool lacks TPM 2.0 support."

with urlopen(base + "/api/schedules", timeout=2) as response:
    assert json.load(response) == {"rules": [], "vault": False, "tpm": False}, "OUBI-SMOKE-011: The initial schedule state is incorrect."

from pathlib import Path
from stat import S_IMODE

mount = Path("/mnt/oubi-crypt/mount")
assert S_IMODE(mount.parent.stat().st_mode) == 0o1777, "OUBI-SMOKE-012: The vault mount parent has unexpected permissions."
mount.mkdir(mode=0o711)
mount.rmdir()

with urlopen(Request(base, headers={"Accept-Language": "en"}), timeout=2) as response:
    page = response.read()
assert b'<html lang="en">' in page, "OUBI-SMOKE-013: The English page has the wrong language."
assert b'id="tag"' in page, "OUBI-SMOKE-014: The Identify button is missing."
assert b'href="/assets/oubi.svg"' in page, "OUBI-SMOKE-015: The page has no Oubi icon link."

with urlopen(base + "/assets/oubi.svg", timeout=2) as response:
    assert response.headers.get_content_type() == "image/svg+xml", "OUBI-SMOKE-016: The SVG icon has the wrong content type."
    assert b"<svg" in response.read(), "OUBI-SMOKE-017: The icon response contains no SVG."
with urlopen(base + "/assets/oubi.webmanifest", timeout=2) as response:
    assert response.headers.get_content_type() == "application/manifest+json", "OUBI-SMOKE-018: The web manifest has the wrong content type."
    icons = json.load(response)["icons"]
for icon in icons:
    with urlopen(base + "/assets/" + icon["src"], timeout=2) as response:
        assert response.headers.get_content_type() == "image/png", "OUBI-SMOKE-019: A shortcut icon has the wrong content type."
        assert response.read(8) == b"\x89PNG\r\n\x1a\n", "OUBI-SMOKE-020: A shortcut icon has an invalid PNG header."

with sqlite3.connect(":memory:") as catalog:
    catalog.execute("CREATE TABLE smoke(path TEXT)")
    catalog.execute("INSERT INTO smoke VALUES ('image.jpg')")
    catalog.commit()
    snapshot = catalog.serialize()
    catalog.deserialize(snapshot)
    assert catalog.execute("SELECT path FROM smoke").fetchone() == ("image.jpg",), "OUBI-SMOKE-021: The SQLite snapshot lost the saved image path."
    assert catalog.execute("SELECT value FROM json_each('[1]')").fetchone() == (1,), "OUBI-SMOKE-022: SQLite JSON queries returned an unexpected result."

from io import BytesIO
from PIL import Image, ImageDraw
from sys import path
from pathlib import Path
from tempfile import TemporaryDirectory

# GPU installers bootstrap their own pip even though the base runtime omits it.
with TemporaryDirectory() as directory:
    subprocess.run([sys.executable, "-m", "venv", directory], check=True)
    subprocess.run([str(Path(directory) / "bin" / "python"), "-m", "pip", "--version"], check=True)

path.insert(0, "/opt/oubi")
from oubi_files import open_image
from oubi_duplicates import MAX_DISTANCE, fingerprint
from oubi_thumbnails import render_jpeg_xl_for_browser, render_thumbnail
from tag_folder import find_pending_images
original = BytesIO()
Image.new("RGB", (2048, 1536)).save(original, "PNG")
preview = render_thumbnail(original.getvalue())
with Image.open(BytesIO(preview)) as image:
    assert image.format == "WEBP" and image.size == (1024, 768), "OUBI-SMOKE-023: The PNG thumbnail has the wrong format or size."

import pillow_jxl
with TemporaryDirectory() as directory:
    folder = Path(directory)
    file = folder / "picture.JXL"
    Image.new("RGBA", (1200, 900), (32, 64, 96, 127)).save(file, "JXL", lossless=True)
    assert find_pending_images([folder], None, False) == (1, [(1, file)]), "OUBI-SMOKE-024: The tagger missed an uppercase JPEG XL extension."
    with open_image(file, jpeg_xl=True) as image:
        assert image.convert("RGB").getpixel((0, 0)) == (32, 64, 96), "OUBI-SMOKE-025: The JPEG XL decoder changed the source pixel."
    with Image.open(BytesIO(render_thumbnail(file.read_bytes(), jpeg_xl=True))) as image:
        assert image.format == "WEBP" and image.size == (1024, 768), "OUBI-SMOKE-026: The JPEG XL thumbnail has the wrong format or size."
        assert image.getpixel((0, 0))[3] == 127, "OUBI-SMOKE-027: The JPEG XL thumbnail lost transparency."
    with Image.open(BytesIO(render_jpeg_xl_for_browser(file.read_bytes()))) as image:
        assert image.format == "PNG" and image.size == (1200, 900), "OUBI-SMOKE-028: The browser fallback has the wrong format or size."
        assert image.getpixel((0, 0)) == (32, 64, 96, 127), "OUBI-SMOKE-029: The browser fallback changed the JPEG XL pixel."

    drawing = Image.new("RGB", (480, 360), "#89aacc")
    draw = ImageDraw.Draw(drawing)
    draw.ellipse((31, 50, 264, 275), fill="#ba2233")
    draw.rectangle((217, 106, 434, 333), fill="#efdf66")
    draw.polygon(((301, 41), (407, 194), (193, 251)), fill="#2a575c")
    drawing.save(file, "JXL", lossless=True)
    smaller = folder / "smaller.jpg"
    drawing.resize((240, 180), Image.Resampling.LANCZOS).save(smaller, quality=65)
    assert (fingerprint(file)[0] ^ fingerprint(smaller)[0]).bit_count() <= MAX_DISTANCE, "OUBI-SMOKE-030: The duplicate detector missed a resized JPEG copy."

import torch
assert not torch.cuda.is_available(), "OUBI-SMOKE-031: CPU image loaded CUDA"
PY
then
    docker logs "$container" >&2
    exit 1
fi
