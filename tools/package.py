"""Build a reproducible HACS archive from an explicit integration-only file set."""

import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "solar_forecast_corrections"
SOURCE = ROOT / "custom_components" / DOMAIN
DIST = ROOT / "dist"
DIST.mkdir(exist_ok=True)
manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
assert manifest["domain"] == DOMAIN
assert manifest["requirements"] == []
files = sorted(path for path in SOURCE.rglob("*") if path.is_file() and path.suffix in (".py", ".json", ".png"))
archive = DIST / f"{DOMAIN}.zip"
with ZipFile(archive, "w", ZIP_DEFLATED) as output:
    for path in files:
        item = ZipInfo(path.relative_to(SOURCE).as_posix(), (2026, 1, 1, 0, 0, 0))
        item.compress_type = ZIP_DEFLATED
        item.external_attr = 0o644 << 16
        output.writestr(item, path.read_bytes())
digest = sha256(archive.read_bytes()).hexdigest()
(DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
print(f"Built {archive.name} v{manifest['version']}: {len(files)} files, SHA-256 {digest}")
