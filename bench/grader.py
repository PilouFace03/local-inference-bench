"""Chargement des épreuves et notation automatique (aucun LLM juge)."""
from __future__ import annotations

import functools
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import yaml

from . import ROOT, Rejected
from .collector import powershell

WEIGHTS = {"logs": 20, "scripts": 25, "summary": 15, "translation": 10, "general": 10, "math": 20}
METHODS = ("checks", "choice", "number", "script")

# --- épreuves ----------------------------------------------------------------


def validate_task(t) -> list[str]:
    if not isinstance(t, dict):
        return ["l'épreuve doit être un objet YAML"]
    errors = [f"champ manquant : {k}" for k in ("prompt", "grading", "expected", "points") if not t.get(k)]
    errors += [f"champ inconnu : {k}" for k in set(t) - {"prompt", "grading", "expected", "points", "source"}]
    if errors:
        return errors
    e, method = t["expected"], t["grading"]
    if method not in METHODS:
        return [f"grading : {method!r} n'est pas dans {', '.join(METHODS)}"]
    if not isinstance(t["points"], int) or t["points"] < 1:
        errors.append("points : entier >= 1")
    if method == "checks":
        if not e.get("required"):
            errors.append("expected.required vide")
        for p in [p for c in e.get("required", []) for p in c["any_of"]] + e.get("forbidden", []):
            try:
                re.compile(p)
            except re.error as err:
                errors.append(f"regex invalide {p!r} : {err}")
            if p != normalize(p):
                errors.append(f"regex {p!r} : écrire en minuscules sans accents (la réponse est normalisée)")
    elif method == "choice" and not e.get("accept"):
        errors.append("expected.accept vide")
    elif method == "number" and not isinstance(e.get("value"), (int, float)):
        errors.append("expected.value : nombre attendu")
    elif method == "script" and (e.get("language") not in ("python", "powershell") or not e.get("tests")):
        errors.append("expected : language (python|powershell) et tests obligatoires")
    return errors


def load_tasks(root: Path | None = None) -> tuple[list[dict], str]:
    """Toutes les épreuves et l'empreinte du jeu : deux scores ne se comparent qu'à empreinte égale."""
    root = root or ROOT / "tasks"
    tasks, digest = [], hashlib.sha256()
    for cat in WEIGHTS:
        files = sorted((root / cat).glob("*.yaml"))
        if not files:
            raise Rejected(f"aucune épreuve dans tasks/{cat}")
        for f in files:
            raw = f.read_bytes().replace(b"\r\n", b"\n")
            digest.update(f"{cat}/{f.name}\0".encode() + raw + b"\0")
            try:
                t = yaml.safe_load(raw)
            except yaml.YAMLError as e:
                raise Rejected(f"{f} illisible : {e}") from e
            errors = validate_task(t)
            if errors:
                raise Rejected(f"épreuve invalide {f} :\n  - " + "\n  - ".join(errors))
            tasks.append({"id": f.stem, "category": cat, **t})
    return tasks, digest.hexdigest()


# --- texte -------------------------------------------------------------------

def strip_reasoning(text: str) -> str:
    """Réponse finale seule. Un bloc jamais refermé signifie qu'il n'y a pas de réponse."""
    text = re.sub(r"<(think|thinking|reasoning)>.*?</\1>", "", text, flags=re.S | re.I)
    text = re.sub(r"<(think|thinking|reasoning)>.*", "", text, flags=re.S | re.I)
    # certains gabarits ouvrent le bloc dans le prompt : seule la fermeture est visible
    return re.split(r"</(?:think|thinking|reasoning)>", text, flags=re.I)[-1].strip()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("œ", "oe").replace("Œ", "oe"))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[ \t\u00a0\u202f]+", " ", text)


def _plain(text: str) -> str:
    text = re.sub(r"\\(?:boxed|text|mathbf)\{([^{}]*)\}", r"\1", text)
    return re.sub(r"[*_`$]", "", text)


def final_answer(text: str) -> str | None:
    """Contenu de la dernière ligne « Réponse : … »."""
    found = re.findall(r"(?:réponse|reponse|answer)(?:\s+finale)?\s*:\s*(\S[^\n]*)", _plain(text), re.I)
    return found[-1].strip() if found else None


_NUMBER = re.compile(r"[-−]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)|\d+)(?:[.,]\d+)?")


def extract_number(text: str) -> float | None:
    answer = final_answer(text)
    if answer is not None:
        found = _NUMBER.findall(answer.rsplit("=", 1)[-1])[:1]
    else:
        # sans la ligne demandée, une réponse coupée citerait l'énoncé : seul un nombre unique est accepté
        found = _NUMBER.findall(_plain(text))
        found = found if len(found) == 1 else []
    if not found:
        return None
    return float(re.sub(r"[ \u00a0\u202f]", "", found[0]).replace("−", "-").replace(",", "."))


# --- méthodes ----------------------------------------------------------------

def grade_checks(expected: dict, answer: str) -> tuple[float, dict]:
    text = normalize(re.sub(r"[*`]", "", answer))
    missing = [c["name"] for c in expected["required"]
               if not any(re.search(p, text, re.S) for p in c["any_of"])]
    forbidden = [p for p in expected.get("forbidden", []) if re.search(p, text, re.S)]
    n = len(expected["required"])
    ratio = max(0.0, (n - len(missing) - len(forbidden)) / n)
    words = len(answer.split())
    limit = expected.get("max_words")
    if limit and words > limit:
        ratio *= limit / words
    return ratio, {"missing": missing, "forbidden": forbidden, "words": words}


def grade_choice(expected: dict, answer: str) -> tuple[float, dict]:
    got = final_answer(answer)
    if got is None:  # réponse nue acceptée, phrase libre refusée
        got = _plain(answer).strip()
    clean = re.sub(r"^\(?([a-d])\)?(?:\s*[).:–-].*)?$", r"\1", normalize(got).strip(" .!"))
    ok = clean in {normalize(a) for a in expected["accept"]}
    return float(ok), {"extracted": got[:200]}


def grade_number(expected: dict, answer: str) -> tuple[float, dict]:
    got = extract_number(answer)
    ok = got is not None and abs(got - expected["value"]) <= expected.get("tolerance", 1e-9)
    return float(ok), {"extracted": got}


# --- scripts -----------------------------------------------------------------

_FENCE = re.compile(r"```[ \t]*([\w+#.-]*)[^\n]*\n(.*?)```", re.S)
_LANGS = {"python": ("python", "py", "python3"), "powershell": ("powershell", "pwsh", "ps1", "ps")}
_NETWORK = {
    "python": r"^\s*(?:import|from)\s+(?:socket|urllib|http|requests|ftplib|smtplib|asyncio|ssl|httpx|aiohttp)\b",
    "powershell": r"Invoke-WebRequest|Invoke-RestMethod|\b(?:iwr|irm|curl|wget)\b|Net\.WebClient|"
                  r"Net\.Http|Net\.Sockets|Start-BitsTransfer|Test-(?:Net)?Connection",
}


def extract_code(answer: str, language: str) -> str | None:
    """Dernier bloc du bon langage, sinon dernier bloc sans langage."""
    blocks = _FENCE.findall(answer)
    for wanted in (_LANGS[language], ("",)):
        match = [code for lang, code in blocks if lang.lower() in wanted]
        if match:
            return match[-1]
    return None


@functools.lru_cache(maxsize=1)
def sandbox() -> str:
    """Meilleure isolation disponible : bwrap (réseau + disque), unshare (réseau), sinon static."""
    if sys.platform == "linux":
        for name, probe in (("bwrap", ["bwrap", "--ro-bind", "/", "/", "--unshare-net", "true"]),
                            ("unshare", ["unshare", "-rn", "true"])):
            if shutil.which(name) and subprocess.run(probe, capture_output=True).returncode == 0:
                return name
    return "static"


def _wrap(cmd: list[str], cwd: str) -> list[str]:
    kind = sandbox()
    if kind == "bwrap":
        return ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--bind", cwd, cwd,
                "--unshare-net", "--unshare-pid", "--die-with-parent", "--chdir", cwd, "--", *cmd]
    return ["unshare", "-rn", "--", *cmd] if kind == "unshare" else cmd


def _interpreter(language: str) -> list[str]:
    if language == "python":
        return [sys.executable, "-I", "-X", "utf8"]
    shell = powershell()
    if not shell:
        raise Rejected("PowerShell introuvable : l'épreuve scripts l'exige (installer pwsh, y compris sous Linux)")
    return [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]


def preflight(tasks: list[dict]) -> dict:
    """Échoue avant le run si un interpréteur manque, plutôt que de noter 0."""
    versions = {}
    for lang in sorted({t["expected"]["language"] for t in tasks if t["grading"] == "script"}):
        exe = _interpreter(lang)[0]
        cmd = ([exe, "--version"] if lang == "python"
               else [exe, "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"])
        versions[lang] = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    return {"sandbox": sandbox(), "interpreters": versions}


def run_script(language: str, code: str, test: dict, timeout: float) -> dict:
    with tempfile.TemporaryDirectory(prefix="bench-", ignore_cleanup_errors=True) as tmp:
        script = Path(tmp) / ("script.py" if language == "python" else "script.ps1")
        # BOM : Windows PowerShell 5.1 lirait sinon le fichier en ANSI
        script.write_text(code, encoding="utf-8" if language == "python" else "utf-8-sig")
        for name, content in (test.get("files") or {}).items():
            (Path(tmp) / name).write_text(content, encoding="utf-8", newline="\n")
        keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PSMODULEPATH", "PROGRAMFILES", "LANG")
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env |= {"HOME": tmp, "USERPROFILE": tmp, "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp, "NO_COLOR": "1",
                "POWERSHELL_TELEMETRY_OPTOUT": "1", "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1"}
        cmd = _wrap([*_interpreter(language), str(script), *map(str, test.get("args", []))], tmp)
        p = subprocess.Popen(cmd, cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True)
        try:
            out, err = p.communicate((test.get("stdin") or "").encode(), timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            else:
                os.killpg(p.pid, signal.SIGKILL)
            p.communicate()
            return {"passed": False, "error": f"timeout {timeout} s"}
    lines = lambda s: [ln.rstrip() for ln in s.replace("\r\n", "\n").strip().split("\n")]  # noqa: E731
    got = out.decode("utf-8", "replace").lstrip("\ufeff")
    passed = p.returncode == 0 and lines(got) == lines(test["stdout"])
    return {"passed": passed, "exit_code": p.returncode, "stdout": got[:2000],
            "stderr": err.decode("utf-8", "replace")[:1000]}


def grade_script(expected: dict, answer: str) -> tuple[float, dict]:
    lang = expected["language"]
    code = extract_code(answer, lang)
    if code is None:
        return 0.0, {"error": "aucun bloc de code"}
    if re.search(_NETWORK[lang], code, re.M | re.I):
        return 0.0, {"error": "accès réseau interdit"}
    results = [run_script(lang, code, t, expected.get("timeout_s", 20)) for t in expected["tests"]]
    return sum(r["passed"] for r in results) / len(results), {"tests": results}


def grade(task: dict, raw_answer: str) -> tuple[float, dict]:
    """(part des points obtenue entre 0 et 1, détail)."""
    answer = strip_reasoning(raw_answer)
    if not answer:
        return 0.0, {"error": "pas de réponse finale"}
    fn = {"checks": grade_checks, "choice": grade_choice, "number": grade_number, "script": grade_script}
    return fn[task["grading"]](task["expected"], answer)


def aggregate(results: list[dict]) -> dict:
    """Score /100 : dans chaque catégorie, points obtenus / points possibles x poids."""
    categories = {}
    for cat, weight in WEIGHTS.items():
        rows = [r for r in results if r["category"] == cat]
        possible = sum(r["points"] for r in rows)
        earned = sum(r["score"] for r in rows)
        categories[cat] = {"weight": weight, "score": round(weight * earned / possible, 4) if possible else 0.0}
    return {"total": round(sum(c["score"] for c in categories.values()), 2), "categories": categories}
