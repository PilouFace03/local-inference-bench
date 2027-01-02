"""Chargement et validation des profils YAML."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

from . import Rejected

FLAVORS = ("mainline", "fork")
BACKENDS = ("vulkan", "rocm", "cuda", "cpu")
OSES = ("windows", "linux")
HEX64 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{7,40}")
BUILD = re.compile(r"b?\d+")
NUM = (int, float)

# champ -> (type, obligatoire)
FIELDS = {
    "": {
        "name": (str, True), "description": (str, True), "engine": (dict, True),
        "hardware_target": (dict, True), "model": (dict, True), "server_args": (list, True),
        "sampling": (dict, True), "bench": (dict, True),
    },
    "engine": {
        "flavor": (str, True), "name": (str, True), "repo": (str, False), "version": (dict, True),
        "binary": (str, True), "backend": (str, True), "os": (str, True), "env": (dict, False),
    },
    "engine.version": {"build": ((str, int), False), "commit": (str, False)},
    "hardware_target": {
        "gpu": (str, True), "vram_gb": (NUM, True), "ram_gb": (NUM, True), "cpu": (str, True),
    },
    "model": {
        "name": (str, False), "repo": (str, True), "files": (list, True), "quant": (str, True),
    },
    "sampling": {
        "temp": (NUM, True), "top_p": (NUM, True), "top_k": (int, True), "min_p": (NUM, True),
        "penalties": (dict, True), "seed": (int, True),
    },
    "sampling.penalties": {
        "repeat": (NUM, True), "presence": (NUM, True), "frequency": (NUM, True),
    },
    "bench": {
        "context_sizes_for_speed": (list, True), "repeats": (int, True),
        "max_tokens": (int, False), "request_timeout_s": (int, False),
    },
}
# Le runner choisit l'adresse ; -hf & co. téléchargeraient un modèle que rien ne vérifie.
FORBIDDEN_ARGS = {
    "--host": "ajouté par le runner", "--port": "ajouté par le runner",
    "-hf": "modèle non vérifiable", "-hfr": "modèle non vérifiable", "--hf-repo": "modèle non vérifiable",
    "-hff": "modèle non vérifiable", "--hf-file": "modèle non vérifiable",
    "-mu": "modèle non vérifiable", "--model-url": "modèle non vérifiable",
}


def _is(value, types) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, types)


def todos(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from todos(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from todos(v, f"{path}[{i}]")
    elif isinstance(node, str) and re.search(r"\bTODO\b", node):
        yield path


def _section(data: dict, dotted: str):
    node = data
    for key in filter(None, dotted.split(".")):
        node = node.get(key) if isinstance(node, dict) else None
    return node


def arg_value(args: list[str], *names: str) -> str | None:
    """Dernière valeur d'un flag, formes `-c 4096` et `--ctx-size=4096`."""
    found = None
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            found = args[i + 1]
        elif "=" in a and a.split("=", 1)[0] in names:
            found = a.split("=", 1)[1]
    return found


def validate(data) -> list[str]:
    """Liste des erreurs ; vide si le profil est valide."""
    if not isinstance(data, dict):
        return ["le profil doit être un objet YAML"]
    errors = []
    for section, fields in FIELDS.items():
        node = _section(data, section)
        if not isinstance(node, dict):
            continue  # absence ou mauvais type déjà signalé par la section parente
        prefix = f"{section}." if section else ""
        for key, (types, required) in fields.items():
            if key not in node or node[key] is None:
                if required:
                    errors.append(f"champ obligatoire manquant : {prefix}{key}")
            elif not _is(node[key], types):
                errors.append(f"type invalide : {prefix}{key}")
            elif node[key] == "":
                errors.append(f"champ vide : {prefix}{key}")
        errors += [f"champ inconnu : {prefix}{k}" for k in node if k not in fields]
    errors += [f"TODO à compléter : {p}" for p in todos(data)]
    if errors:
        return errors

    eng = data["engine"]
    for key, allowed in (("flavor", FLAVORS), ("backend", BACKENDS), ("os", OSES)):
        if eng[key] not in allowed:
            errors.append(f"engine.{key} : {eng[key]!r} n'est pas dans {', '.join(allowed)}")
    if eng["flavor"] == "fork" and not eng.get("repo"):
        errors.append("champ obligatoire manquant : engine.repo (fork)")
    ver = eng["version"]
    if not ver.get("build") and not ver.get("commit"):
        errors.append("engine.version : il faut build et/ou commit")
    if ver.get("build") and not BUILD.fullmatch(str(ver["build"])):
        errors.append("engine.version.build : format attendu b1234")
    if ver.get("commit") and not COMMIT.fullmatch(ver["commit"]):
        errors.append("engine.version.commit : 7 à 40 caractères hexadécimaux (entre guillemets)")

    names = []
    if not data["model"]["files"]:
        errors.append("model.files : au moins un fichier")
    for i, f in enumerate(data["model"]["files"]):
        if not isinstance(f, dict) or not isinstance(f.get("path"), str) or set(f) - {"path", "sha256"}:
            errors.append(f"model.files[{i}] : attendu {{path, sha256 optionnel}}")
            continue
        names.append(f["path"])
        if f.get("sha256") is not None and not HEX64.fullmatch(str(f["sha256"])):
            errors.append(f"model.files[{i}].sha256 : 64 caractères hexadécimaux en minuscules")

    args = data["server_args"]
    if not args or not all(isinstance(a, str) for a in args):
        errors.append("server_args : liste non vide de chaînes (mettre les nombres entre guillemets)")
        return errors
    for a in args:
        flag = a.split("=", 1)[0]
        if flag in FORBIDDEN_ARGS:
            errors.append(f"server_args : {flag} interdit ({FORBIDDEN_ARGS[flag]})")
        if a.endswith(".gguf") and a.split("=", 1)[-1].replace("{models}/", "") not in names:
            errors.append(f"server_args : {a} absent de model.files, son sha256 ne serait pas vérifié")
    if not arg_value(args, "-m", "--model"):
        errors.append("server_args : -m manquant")

    b = data["bench"]
    sizes = b["context_sizes_for_speed"]
    if not sizes or not all(_is(s, int) and s >= 512 for s in sizes):
        errors.append("bench.context_sizes_for_speed : entiers >= 512")
    else:
        ctx = arg_value(args, "-c", "--ctx-size")
        if ctx is None or not ctx.isdigit():
            errors.append("server_args : -c manquant ou non numérique")
        elif 0 < int(ctx) < max(sizes):
            errors.append(f"bench.context_sizes_for_speed : {max(sizes)} dépasse -c {ctx}")
    if b["repeats"] < 1:
        errors.append("bench.repeats : au moins 1")
    for key in ("max_tokens", "request_timeout_s"):
        if b.get(key) is not None and b[key] < 1:
            errors.append(f"bench.{key} : au moins 1")
    return errors


def model_name(data: dict) -> str:
    m = data["model"]
    return m.get("name") or re.sub(r"-GGUF$", "", m["repo"].rsplit("/", 1)[-1], flags=re.I)


class Incomplete(Rejected):
    """Seuls des TODO restent à remplir : listable, mais pas exécutable."""


def load(path, allow_todo: bool = False) -> dict:
    """Profil validé, ou Rejected (Incomplete s'il ne manque que des TODO)."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise Rejected(f"{path} illisible : {e}") from e
    errors = validate(data)
    if errors and all(e.startswith("TODO") for e in errors):
        if allow_todo:
            return data
        raise Incomplete(f"profil incomplet {path} :\n  - " + "\n  - ".join(errors))
    if errors:
        raise Rejected(f"profil invalide {path} :\n  - " + "\n  - ".join(errors))
    return data


def file_sha256(path) -> str:
    # fins de ligne normalisées : même empreinte sous Windows et Linux
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
