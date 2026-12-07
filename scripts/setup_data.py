"""Download the public Hadoop data LogPulse needs into data/ (nothing here is committed).

    uv run python -m scripts.setup_data

Raw logs come from LogHub (Zenodo). The split files and event templates come from
ait-aecid/anomaly-detection-log-datasets (GPL-3.0, so they are downloaded rather than copied into this repo).
Every file is checked against a known SHA-256 before it is used.
"""
from __future__ import annotations

import hashlib
import io
import sys
import tarfile
from pathlib import Path
from urllib.request import urlopen

from app.config import get_settings
from app.utils.scenarios import raw_dir

LOGS_URL = "https://zenodo.org/record/3227177/files/Hadoop.tar.gz"
LOGS_SHA256 = "f34fcd2494213ed34ede881a3500d0046508149321dda5ed45e7011f2ab640ea"
SPLITS_URL = "https://raw.githubusercontent.com/ait-aecid/anomaly-detection-log-datasets/main/"
FILES = {
    "templates/Hadoop_templates.csv": "82cb6bbe6b04eb12d6d5d7852066b7bf2578d69d79e389c318a30db0cf55fe1d",
    "hadoop_loghub/hadoop_train": "9f927a080013c27dead4d66f9be5e3510d0a070d79e5228cb96c8adc23090917",
    "hadoop_loghub/hadoop_test_normal": "95c59fd2e76b54330b99262ea9a22909f94637e3dc059e55f403f74f59c2fcc6",
    "hadoop_loghub/hadoop_test_abnormal": "6c772e45128e0f1c75218aec4840d009545d1e06706bf73d6476384f227accd6",
    "hadoop_loghub/hadoop_test_abnormal_disk_full": "7ba2f2d68baafc2c1808882400130945e6fac141b57fa00cb6b37d3e426947c9",
    "hadoop_loghub/hadoop_test_abnormal_machine_down": "67bd0a27086f6e9373e57f480a8526789b481a8a1c303db950bf8db838e878d5",
    "hadoop_loghub/hadoop_test_abnormal_network_disconnection": "f377427d312a38cafc75de10ee2741ebd63544e49f00ecb50281329bac3e2e60",
}


def download(url: str, sha256: str) -> bytes:
    print(f"downloading {url}")
    with urlopen(url, timeout=120) as response:  # noqa: S310 - fixed https URLs above
        body = response.read()
    if hashlib.sha256(body).hexdigest() != sha256:
        sys.exit(f"Checksum mismatch for {url}; the file was not saved.")
    return body


def main() -> None:
    data = get_settings().data_dir
    raw = raw_dir(data)
    if not any(raw.glob("application_*/*.log")):
        raw.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(download(LOGS_URL, LOGS_SHA256)), mode="r:gz") as archive:
            archive.extractall(raw, filter="data")
    target = data / "hadoop_loghub"
    target.mkdir(parents=True, exist_ok=True)
    for source, sha256 in FILES.items():
        path = target / Path(source).name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            path.write_bytes(download(SPLITS_URL + source, sha256))
    print(f"data ready in {data}")


if __name__ == "__main__":
    main()
