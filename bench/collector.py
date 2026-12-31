"""Mesures : matériel, vitesse, mémoire au pic, requêtes de chat."""
from __future__ import annotations

import json
import os
import platform
import random
import re
import shutil
import statistics
import subprocess
import threading
import time
from pathlib import Path

import requests

from . import ROOT

GEN_TOKENS = 256      # tokens générés par mesure de vitesse
TEMPLATE_MARGIN = 128  # gabarit de chat + consigne


class RequestFailed(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# --- matériel ----------------------------------------------------------------

def powershell() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


def detect_hardware() -> dict:
    """Sortie JSON de tools/detect-hardware ; les champs non détectés restent null."""
    if os.name == "nt":
        cmd = [powershell() or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(ROOT / "tools" / "detect-hardware.ps1"), "-Json"]
    else:
        cmd = ["bash", str(ROOT / "tools" / "detect-hardware.sh"), "--json"]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=120, stdin=subprocess.DEVNULL).stdout
        return json.loads(out.decode("utf-8", "replace").lstrip("\ufeff"))
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        return {"os": platform.platform(), "cpu": None, "ram_gb": None, "gpus": [],
                "error": f"detect-hardware a échoué : {e}"}


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _vram_nvidia():
    vals = [int(v) for v in re.findall(r"^\s*(\d+)\s*$", _run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]), re.M)]
    return max(vals) if vals else None


def _vram_sysfs():
    vals = []
    for p in Path("/sys/class/drm").glob("card*/device/mem_info_vram_used"):
        try:
            vals.append(int(p.read_text()) // 2**20)
        except (OSError, ValueError):
            pass
    return max(vals) if vals else None


def _vram_rocm():
    vals = [int(v) // 2**20 for v in re.findall(
        r"VRAM Total Used Memory \(B\):\s*(\d+)", _run(["rocm-smi", "--showmeminfo", "vram"]))]
    return max(vals) if vals else None


_WIN_LOOP = r"""
$ErrorActionPreference = 'SilentlyContinue'
while ($true) {
  $v = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
        Measure-Object DedicatedUsage -Maximum).Maximum
  $r = if (%PID% -gt 0) { (Get-Process -Id %PID%).PeakWorkingSet64 }
  [Console]::Out.WriteLine("$v;$r"); [Console]::Out.Flush()
  Start-Sleep -Seconds 1
}
"""


class MemorySampler:
    """Pic de VRAM (toute la carte, pas seulement le serveur) et de RAM du serveur, en Mio."""

    def __init__(self, server):
        self.server = server
        self.vram = self.ram = self.vram_source = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._windows if os.name == "nt" else self._posix, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join(15)

    def _keep(self, vram, ram):
        if vram is not None:
            self.vram = max(self.vram or 0, vram)
        if ram is not None:
            self.ram = max(self.ram or 0, ram)

    def _pid(self):
        return self.server.proc.pid if self.server.proc else 0

    def _posix(self):
        for name, probe in (("nvidia-smi", _vram_nvidia), ("sysfs amdgpu", _vram_sysfs), ("rocm-smi", _vram_rocm)):
            if probe() is not None:
                self.vram_source = name
                break
        else:
            probe = lambda: None  # noqa: E731
        while True:
            ram = None
            try:
                status = Path(f"/proc/{self._pid()}/status").read_text()
                ram = int(re.search(r"VmHWM:\s*(\d+)", status)[1]) // 1024
            except (OSError, TypeError):
                pass
            self._keep(probe(), ram)
            if self._stop.wait(1):
                return

    def _windows(self):
        shell = powershell()
        while shell and not self._stop.is_set():
            pid = self._pid()  # change si le serveur est relancé après un crash
            p = subprocess.Popen([shell, "-NoProfile", "-Command", _WIN_LOOP.replace("%PID%", str(pid))],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            for line in p.stdout:
                vram, _, ram = line.strip().partition(";")
                self._keep(int(vram) // 2**20 if vram.isdigit() else None,
                           int(ram) // 2**20 if ram.isdigit() else None)
                if vram.isdigit():
                    self.vram_source = "compteurs Windows"
                if self._stop.is_set() or pid != self._pid():
                    break
            p.kill()
            p.wait()

    def result(self) -> dict:
        return {"vram_mb": self.vram, "vram_source": self.vram_source, "ram_mb": self.ram}


# --- chat --------------------------------------------------------------------

def sampling_payload(profile: dict) -> dict:
    s = profile["sampling"]
    return {"temperature": s["temp"], "top_p": s["top_p"], "top_k": s["top_k"], "min_p": s["min_p"],
            "repeat_penalty": s["penalties"]["repeat"], "presence_penalty": s["penalties"]["presence"],
            "frequency_penalty": s["penalties"]["frequency"], "seed": s["seed"]}


def chat(url: str, prompt: str, timeout: float, **params) -> dict:
    """/v1/chat/completions en streaming. `timeout` borne la requête entière."""
    body = {"messages": [{"role": "user", "content": prompt}], "stream": True,
            "stream_options": {"include_usage": True}, "cache_prompt": False, **params}
    out = {"content": "", "reasoning": "", "finish_reason": None, "timings": None, "usage": None}
    start = time.perf_counter()
    first = last = None
    done = False
    try:
        # le délai de lecture couvre le traitement du prompt, pendant lequel rien n'arrive
        with requests.post(url + "/v1/chat/completions", json=body, stream=True, timeout=(10, timeout)) as r:
            if not r.ok:
                raise RequestFailed("http", f"HTTP {r.status_code} : {r.text[:500]}")
            for line in r.iter_lines():
                now = time.perf_counter()
                if now - start > timeout:
                    raise RequestFailed("timeout", f"requête interrompue après {timeout:.0f} s")
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    done = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise RequestFailed("server", json.dumps(event["error"], ensure_ascii=False)[:500])
                out["timings"] = event.get("timings") or out["timings"]
                out["usage"] = event.get("usage") or out["usage"]
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    text, think = delta.get("content") or "", delta.get("reasoning_content") or ""
                    if text or think:
                        first = first or now
                        last = now
                    out["content"] += text
                    out["reasoning"] += think
                    out["finish_reason"] = choice.get("finish_reason") or out["finish_reason"]
    except requests.Timeout as e:
        raise RequestFailed("timeout", f"pas de réponse après {timeout:.0f} s") from e
    except (requests.RequestException, ValueError) as e:
        raise RequestFailed("connection", str(e)[:500]) from e
    if not done and out["finish_reason"] is None:
        raise RequestFailed("connection", "flux coupé avant la fin de la réponse")
    out["ttft_ms"] = (first - start) * 1000 if first else None
    out["decode_s"] = last - first if first else None
    return out


# --- vitesse -----------------------------------------------------------------

def count_tokens(url: str, text: str) -> int | None:
    try:
        r = requests.post(url + "/tokenize", json={"content": text}, timeout=300)
        tokens = r.json().get("tokens") if r.ok else None
    except (requests.RequestException, ValueError, AttributeError):
        return None
    return len(tokens) if isinstance(tokens, list) else None


def speed_from(response: dict, count=lambda text: None) -> dict:
    """Débits d'une réponse : `timings` du serveur, sinon horloge client."""
    t = response.get("timings") or {}
    out = {"ttft_ms": response["ttft_ms"], "draft_acceptance": None}
    if t.get("draft_n"):
        out["draft_acceptance"] = t.get("draft_n_accepted", 0) / t["draft_n"]
    if t.get("prompt_per_second") and t.get("predicted_per_second"):
        return {**out, "speed_source": "server", "pp_tps": t["prompt_per_second"], "tg_tps": t["predicted_per_second"],
                "prompt_tokens": t.get("prompt_n"), "gen_tokens": t.get("predicted_n")}
    usage = response.get("usage") or {}
    n_prompt = usage.get("prompt_tokens") or count(response.get("prompt", ""))
    n_gen = usage.get("completion_tokens") or count(response["reasoning"] + response["content"])
    if not n_prompt or not n_gen or n_gen < 2 or not response["ttft_ms"] or not response["decode_s"]:
        raise RequestFailed("no_speed", "ni timings, ni usage, ni /tokenize : débit non mesurable")
    # le TTFT inclut réseau local et 1er token : pp légèrement sous-estimé
    return {**out, "speed_source": "client", "pp_tps": n_prompt / (response["ttft_ms"] / 1000),
            "tg_tps": (n_gen - 1) / response["decode_s"], "prompt_tokens": n_prompt, "gen_tokens": n_gen}


_WORDS = ("serveur mémoire réseau module calcul fichier journal tampon signal vecteur couche matrice noyau "
          "processus requête index table colonne segment canal horloge registre bus disque cache pilote "
          "système paquet jeton contexte modèle fenêtre lecture écriture erreur valeur clé bloc page file").split()


def synthetic_prompt(url: str, tokens: int, seed: int) -> str:
    """Texte déterministe d'environ `tokens` tokens, jamais plus si /tokenize répond."""
    rng = random.Random(seed)
    sample = " ".join(rng.choice(_WORDS) for _ in range(2000))
    per_word = (count_tokens(url, sample) or 2 * 2000) / 2000
    words = [rng.choice(_WORDS) for _ in range(max(1, int(tokens / per_word)))]
    n = count_tokens(url, " ".join(words))
    if n and n > tokens:
        words = words[: int(len(words) * tokens / n * 0.998)]
    return " ".join(words) + "\n\nÉcris une longue suite à ce texte."


def measure_speed(url: str, size: int, repeats: int, seed: int, timeout: float) -> dict:
    """Contexte rempli jusqu'à `size` tokens, génération comprise. Médiane des répétitions."""
    runs = []
    for i in range(repeats):
        prompt = synthetic_prompt(url, size - GEN_TOKENS - TEMPLATE_MARGIN, seed + size + i)
        r = chat(url, prompt, timeout, temperature=0, seed=seed, max_tokens=GEN_TOKENS, ignore_eos=True)
        runs.append(speed_from({**r, "prompt": prompt}, lambda text: count_tokens(url, text)))
    accept = [r["draft_acceptance"] for r in runs if r["draft_acceptance"] is not None]
    return {
        "context_size": size, "status": "ok",
        # une seule mesure client suffit à dégrader la confiance de la ligne
        "speed_source": "client" if any(r["speed_source"] == "client" for r in runs) else "server",
        "pp_tps": statistics.median(r["pp_tps"] for r in runs),
        "tg_tps": statistics.median(r["tg_tps"] for r in runs),
        "ttft_ms": statistics.median(r["ttft_ms"] for r in runs),
        "draft_acceptance": statistics.mean(accept) if accept else None,
        "error": None, "runs": runs,
    }
