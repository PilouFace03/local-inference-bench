"""Lancement de llama-server et vérification que ce qui tourne est bien le profil."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import ROOT, Rejected
from .profile import arg_value

WINDOWS = os.name == "nt"
SHA_CACHE = ROOT / ".cache" / "sha256.json"

# --- version -----------------------------------------------------------------

_VERSION_PATTERNS = (
    # llama.cpp récent et Avalon : « version: 0.8.0-dev (build 58, commit 1e9a6d4) »
    re.compile(r"build\s+b?(?P<build>\d+)\s*,\s*commit\s+(?P<commit>[0-9a-f]{7,40})\b", re.I),
    # llama.cpp historique : « version: 6123 (abcdef01) »
    re.compile(r"version:\s*b?(?P<build>\d+)\s*\((?P<commit>[0-9a-f]{7,40})\)", re.I),
    # /props build_info et system_fingerprint : « b6123-abcdef01 »
    re.compile(r"\bb(?P<build>\d+)-(?P<commit>[0-9a-f]{7,40})\b", re.I),
)
_COMMIT_ONLY = re.compile(r"\b(?:commit|revision|git|sha)\b[\s:=(]*(?P<commit>[0-9a-f]{7,40})\b", re.I)
_BUILD_ONLY = re.compile(r"\bb(?:uild)?[\s:=]*(?P<build>\d{2,})\b", re.I)


def parse_version(text: str) -> dict:
    """{'build': int|None, 'commit': str|None}, en tolérant le format propre à un fork."""
    for pattern in _VERSION_PATTERNS:
        m = pattern.search(text)
        if m:
            return {"build": int(m["build"]), "commit": m["commit"].lower()}
    c, b = _COMMIT_ONLY.search(text), _BUILD_ONLY.search(text)
    return {"build": int(b["build"]) if b else None, "commit": c["commit"].lower() if c else None}


def check_version(expected: dict, detected: dict, source: str) -> None:
    """Rejette si un champ déclaré diffère, ou si aucun n'a pu être comparé."""
    compared = False
    want_commit, got_commit = expected.get("commit"), detected.get("commit")
    if want_commit and got_commit:
        compared = True
        n = min(len(want_commit), len(got_commit))
        if want_commit[:n] != got_commit[:n]:
            raise Rejected(f"commit différent ({source}) : profil {want_commit}, serveur {got_commit}")
    want_build, got_build = expected.get("build"), detected.get("build")
    if want_build and got_build is not None:
        compared = True
        if int(str(want_build).lstrip("b")) != got_build:
            raise Rejected(f"build différent ({source}) : profil {want_build}, serveur b{got_build}")
    if not compared:
        raise Rejected(f"version du moteur non identifiable ({source}) : lu {detected}, attendu {expected}")


def _probe(binary: str, flag: str, env: dict | None) -> str:
    try:
        p = subprocess.run([binary, flag], capture_output=True, text=True, errors="replace",
                           timeout=60, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Rejected(f"`{binary} {flag}` a échoué : {e}") from e
    if p.returncode and not (p.stdout + p.stderr).strip():
        # sous Windows, une DLL introuvable arrête le programme sans aucun message
        raise Rejected(f"`{binary} {flag}` s'arrête sans rien afficher (code {p.returncode}). Il manque sans doute "
                       "une DLL : ajoutez le dossier bin de ROCm, CUDA ou Vulkan au PATH, puis relancez.")
    return p.stdout + "\n" + p.stderr  # --version écrit sur stderr


_DEVICE = re.compile(r"^\s+([A-Za-z]+)\d*:\s*(.+)$", re.M)
_DEVICE_PREFIX = {"vulkan": "vulkan", "rocm": "rocm", "cuda": "cuda"}


def parse_devices(text: str) -> list[dict] | None:
    """Périphériques de `--list-devices`, None si la sortie n'est pas reconnue."""
    if "Available devices" not in text:
        return None
    return [{"backend": m[1].lower(), "name": m[2].strip()}
            for m in _DEVICE.finditer(text.split("Available devices", 1)[1])]


def check_backend(backend: str, devices: list[dict] | None) -> bool | None:
    """True = vérifié, None = invérifiable. Rejette si le binaire n'a pas le backend annoncé."""
    if devices is None:
        return None
    if backend == "cpu":
        if devices:
            raise Rejected("backend cpu annoncé, mais le binaire voit : "
                           + ", ".join(d["name"] for d in devices))
        return True
    if not any(d["backend"].startswith(_DEVICE_PREFIX[backend]) for d in devices):
        seen = ", ".join(f"{d['backend']} ({d['name']})" for d in devices) or "aucun GPU"
        raise Rejected(f"backend {backend} annoncé, mais --list-devices donne : {seen}")
    return True


# --- sha256 ------------------------------------------------------------------

def sha256_file(path, cache_file: Path | None = None) -> str:
    """sha256 mis en cache par chemin + taille + mtime."""
    cache_file = cache_file or SHA_CACHE
    path = Path(path).resolve()
    st = path.stat()
    stamp = [st.st_size, st.st_mtime_ns]
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    hit = cache.get(str(path))
    if hit and hit["stamp"] == stamp:
        return hit["sha256"]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    cache[str(path)] = {"stamp": stamp, "sha256": h.hexdigest()}
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    os.replace(tmp, cache_file)
    return h.hexdigest()


def check_files(profile: dict, models_dir: Path, cache_file: Path | None = None) -> list[dict]:
    """Empreinte de chaque GGUF ; calculée si le profil ne la donne pas, comparée sinon."""
    out = []
    for f in profile["model"]["files"]:
        path = models_dir / f["path"]
        if not path.is_file():
            raise Rejected(f"GGUF introuvable : {path} (voir --models-dir)")
        digest = sha256_file(path, cache_file)
        if f.get("sha256") and f["sha256"] != digest:
            raise Rejected(f"sha256 différent pour {f['path']} :\n  profil {f['sha256']}\n  fichier {digest}")
        out.append({"path": f["path"], "size": path.stat().st_size, "sha256": digest,
                    "sha256_source": "verified" if f.get("sha256") else "computed"})
    return out


# --- serveur -----------------------------------------------------------------

_OOM = re.compile(r"out of (?:device |host |video )?memory|OutOfDeviceMemory|OutOfHostMemory|bad_alloc|"
                  r"failed to allocate|unable to allocate|cannot allocate memory", re.I)


def is_oom(log: str) -> bool:
    return bool(_OOM.search(log))


def resolve_binary(profile: dict, override: str | None) -> str:
    wanted = override or os.environ.get("BENCH_LLAMA_SERVER") or profile["engine"]["binary"]
    found = shutil.which(os.path.expanduser(wanted))
    if not found:
        raise Rejected(f"binaire introuvable : {wanted} (voir --binary)")
    return str(Path(found).resolve())


class Server:
    """llama-server lancé par le runner, ou déjà en marche (attach)."""

    def __init__(self, url: str, command: list[str] | None = None, env: dict | None = None):
        self.url, self.command, self.env = url.rstrip("/"), command, env
        self.proc: subprocess.Popen | None = None
        self._log = tempfile.TemporaryFile() if command else None

    @classmethod
    def from_profile(cls, profile: dict, binary: str, models_dir: Path, port: int | None = None):
        if port is None:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        args = [a.replace("{models}", str(models_dir)) for a in profile["server_args"]]
        return cls(f"http://127.0.0.1:{port}",
                   [binary, *args, "--host", "127.0.0.1", "--port", str(port)], engine_env(profile))

    @property
    def attached(self) -> bool:
        return self.command is None

    def alive(self) -> bool:
        if self.attached:
            try:
                return requests.get(self.url + "/health", timeout=5).ok
            except requests.RequestException:
                return False
        return self.proc is not None and self.proc.poll() is None

    def settle(self) -> None:
        """Connexion rompue : laisse au processus le temps de finir de mourir avant de juger."""
        if self.proc is not None:
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass

    def start(self, timeout: float = 1800) -> None:
        """Lance et attend /health. RuntimeError si le serveur meurt ou ne répond pas."""
        self._log.seek(0)
        self._log.truncate()
        self.proc = subprocess.Popen(self.command, stdout=self._log, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=self.env)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server s'est arrêté au démarrage (code {self.proc.returncode})")
            try:
                if requests.get(self.url + "/health", timeout=5).ok:
                    return
            except requests.RequestException:
                pass
            time.sleep(0.5)
        self.stop()
        raise RuntimeError(f"llama-server pas prêt après {timeout:.0f} s")

    def stop(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate() if WINDOWS else self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def log_tail(self, max_bytes: int = 6000) -> str:
        if self._log is None:
            return ""
        size = os.fstat(self._log.fileno()).st_size
        # descripteur dupliqué par le serveur : pread évite de déplacer sa position d'écriture
        if hasattr(os, "pread"):
            raw = os.pread(self._log.fileno(), max_bytes, max(0, size - max_bytes))
        else:
            self._log.seek(max(0, size - max_bytes))
            raw = self._log.read(max_bytes)
            self._log.seek(0, os.SEEK_END)
        return raw.decode("utf-8", "replace")

    def props(self) -> dict | None:
        try:
            r = requests.get(self.url + "/props", timeout=30)
            data = r.json() if r.ok else None
        except (requests.RequestException, ValueError):
            return None
        return data if isinstance(data, dict) else None


def engine_env(profile: dict) -> dict:
    return {**os.environ, **{k: str(v) for k, v in (profile["engine"].get("env") or {}).items()}}


def props_n_ctx(props: dict | None) -> int | None:
    n = ((props or {}).get("default_generation_settings") or {}).get("n_ctx")
    return n if isinstance(n, int) and n > 0 else None


def identify_binary(profile: dict, binary: str) -> dict:
    """Vérifie version et backend avant tout lancement."""
    env = engine_env(profile)
    raw = _probe(binary, "--version", env)
    detected = parse_version(raw)
    check_version(profile["engine"]["version"], detected, "--version")
    devices = parse_devices(_probe(binary, "--list-devices", env))
    return {"detected": {**detected, "raw": raw.strip()[:500], "source": "--version"}, "devices": devices,
            "backend_verified": check_backend(profile["engine"]["backend"], devices)}


def check_running(profile: dict, props: dict | None, models_dir: Path, attached: bool) -> dict | None:
    """Compare /props au profil. Obligatoire en attach : c'est la seule preuve disponible."""
    if props is None:
        if attached:
            raise Rejected("/props indisponible : impossible de vérifier la version du serveur attaché")
        return None
    info = str(props.get("build_info") or "")
    detected = parse_version(info)
    if attached or detected["commit"] or detected["build"] is not None:
        check_version(profile["engine"]["version"], detected, "/props")

    args = profile["server_args"]
    wanted = Path((arg_value(args, "-m", "--model") or "").replace("{models}", str(models_dir)))
    running = str(props.get("model_path") or "")
    if running:
        same = (os.path.realpath(running) == os.path.realpath(wanted)
                if os.path.isabs(running) else re.split(r"[\\/]", running)[-1] == wanted.name)
        if not same:
            raise Rejected(f"modèle différent (/props) : profil {wanted}, serveur {running}")
    elif attached:
        raise Rejected("/props ne donne pas model_path : modèle du serveur attaché inconnu")

    n_ctx, ctx = props_n_ctx(props), int(arg_value(args, "-c", "--ctx-size"))
    if attached and n_ctx and ctx:
        slot = ctx // max(1, int(arg_value(args, "-np", "--parallel") or props.get("total_slots") or 1))
        if abs(n_ctx - slot) > 256:  # llama.cpp arrondit la taille du contexte
            raise Rejected(f"contexte différent (/props) : profil {slot} par slot, serveur {n_ctx}")
    return {**detected, "raw": info, "source": "/props"}


def check_attach_url(url: str) -> None:
    host = urlparse(url).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise Rejected("--attach n'accepte qu'un serveur local : le matériel et le sha256 des GGUF "
                       "d'une autre machine ne peuvent pas être vérifiés. Lancez le banc sur cette machine.")
