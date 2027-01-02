import copy
import hashlib
import os
from pathlib import Path

import pytest
import yaml

from bench import launcher

FAKE = Path(__file__).with_name("fake_llama_server.py")
GGUF = b"GGUF factice"

PROFILE = {
    "name": "test", "description": "profil de test",
    "engine": {"flavor": "fork", "name": "Avalon", "repo": "https://example.org/avalon",
               "version": {"commit": "0a9a0737285229f7a0373dad2b3cd1123cee0395"},
               "binary": "llama-server", "backend": "vulkan", "os": "windows" if os.name == "nt" else "linux"},
    "hardware_target": {"gpu": "test", "vram_gb": 16, "ram_gb": 32, "cpu": "test"},
    "model": {"repo": "org/Modele-GGUF", "quant": "Q4", "files": [{"path": "m.gguf"}]},
    "server_args": ["-m", "{models}/m.gguf", "-c", "4096"],
    "sampling": {"temp": 0, "top_p": 1, "top_k": 1, "min_p": 0,
                 "penalties": {"repeat": 1.0, "presence": 0, "frequency": 0}, "seed": 1},
    "bench": {"context_sizes_for_speed": [1024, 4096], "repeats": 1, "request_timeout_s": 20},
}


@pytest.fixture
def profile():
    return copy.deepcopy(PROFILE)


@pytest.fixture
def sha():
    return hashlib.sha256(GGUF).hexdigest()


@pytest.fixture
def bench_dir(tmp_path, monkeypatch):
    """Dossier isolé avec un GGUF factice ; le cache de sha256 du dépôt n'est pas touché."""
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "m.gguf").write_bytes(GGUF)
    monkeypatch.setattr(launcher, "SHA_CACHE", tmp_path / "sha.json")
    return tmp_path


@pytest.fixture
def write_profile(bench_dir):
    def write(data):
        path = bench_dir / "p.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return path
    return write
