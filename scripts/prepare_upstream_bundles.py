"""Verify pinned official encrypted bundles and unpack them locally for AppWorld."""
import hashlib
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".upstream"
APPWORLD = ROOT / ".appworld"
DIGESTS = {
    "apps.bundle": "88d21fc526c1655bb3eee4adfca78ccac793921e4506f28f734ecdb19af77a62",
    "tests.bundle": "7b93343db5efd81b542e68e68150dd5ea5d59d8dcd64137d41bde4027b235dc9",
    "data-0.2.0.bundle": "c9299e6cafe92bce4592a3c117c047c973d1554a667c21dd81537e78ab2f532e",
}


def main():
    source = LOCAL / "appworld-src/src/appworld/.source"
    verified = {}
    for name, digest in DIGESTS.items():
        candidates = (LOCAL / name, source / name)
        for path in candidates:
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                verified[name] = path
                break
        else:
            raise RuntimeError(f"Missing matching bundle: {name}. See the environment guide.")

    os.environ.update(APPWORLD_ROOT=str(APPWORLD), APPWORLD_CACHE=str(APPWORLD / "cache"),
                      PYTHON_DOTENV_DISABLED="1")
    from appworld.common.constants import PASSWORD, SALT
    from appworld.common.crypto import unpack_bundle
    from appworld.install import install_package

    for name in ("apps.bundle", "tests.bundle"):
        target = source / name
        if target != verified[name]:
            shutil.copyfile(verified[name], target)
    install_package()
    unpack_bundle(bundle_file_path=str(verified["data-0.2.0.bundle"]), base_directory=str(APPWORLD),
                  password=PASSWORD, salt=SALT)
    if (APPWORLD / "data/version.txt").read_text().strip() != "0.2.0":
        raise RuntimeError("Unexpected installed data version")


if __name__ == "__main__":
    main()
