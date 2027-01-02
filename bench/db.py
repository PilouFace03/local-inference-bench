"""Résultats : JSON immuables dans raw/, index SQLite reconstructible."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from . import ROOT

RESULTS = ROOT / "benchmarks" / "results"
SCHEMA = ROOT / "schemas" / "result.schema.json"
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(value, name: str) -> bool:
    if name in ("number", "integer"):
        return isinstance(value, int if name == "integer" else (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def schema_errors(value, schema: dict, path: str = "$") -> list[str]:
    """Sous-ensemble de JSON Schema suffisant pour notre contrat, sans dépendance de plus."""
    types = schema.get("type")
    if types:
        types = [types] if isinstance(types, str) else types
        if not any(_type_ok(value, t) for t in types):
            return [f"{path} : type {'/'.join(types)} attendu"]
    errors = []
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path} : {value!r} n'est pas dans {schema['enum']}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        errors.append(f"{path} : ne respecte pas {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            errors.append(f"{path} : {value} hors bornes")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        errors += [f"{path}.{k} : manquant" for k in schema.get("required", []) if k not in value]
        for k, v in value.items():
            if k in props:
                errors += schema_errors(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{k} : champ inconnu")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors += schema_errors(v, schema["additionalProperties"], f"{path}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            errors += schema_errors(v, schema["items"], f"{path}[{i}]")
    return errors


def validate_result(result: dict) -> list[str]:
    return schema_errors(result, json.loads(SCHEMA.read_text(encoding="utf-8")))


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "-", text).strip("-")


def write_raw(result: dict, model: str, raw_dir: Path) -> Path:
    errors = validate_result(result)
    if errors:
        raise ValueError("résultat non conforme au schéma :\n  - " + "\n  - ".join(errors))
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    h = hashlib.sha256(text.encode()).hexdigest()[:8]
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_dir / f"{result['started_at'][:10]}_{slug(model)}_{slug(result['profile']['name'])}_{h}.json"
    with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x" : jamais d'écrasement
        f.write(text)
    return path


def load_raw(raw_dir: Path) -> list[dict]:
    """Résultats triés par nom de fichier. Vérifie que le hash du nom correspond toujours au contenu."""
    results = []
    for path in sorted(raw_dir.glob("*.json")):
        data = path.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest()[:8] != path.stem.rsplit("_", 1)[-1]:
            raise ValueError(f"{path.name} a été modifié après écriture (hash différent)")
        result = json.loads(data)
        errors = validate_result(result)
        if errors:
            raise ValueError(f"{path.name} non conforme : " + " ; ".join(errors[:5]))
        results.append({**result, "_file": path.name})
    return results


_DDL = """
CREATE TABLE runs (file TEXT PRIMARY KEY, started_at TEXT, status TEXT, model TEXT, quant TEXT, profile TEXT,
  engine TEXT, build INTEGER, "commit" TEXT, backend TEXT, score REAL, tasks_sha256 TEXT, vram_mb INTEGER, ram_mb INTEGER);
CREATE TABLE speeds (file TEXT REFERENCES runs, context_size INTEGER, status TEXT, speed_source TEXT,
  pp_tps REAL, tg_tps REAL, ttft_ms REAL, draft_acceptance REAL);
CREATE TABLE task_scores (file TEXT REFERENCES runs, category TEXT, task TEXT, score REAL, points INTEGER);
"""


def rebuild(results: list[dict], db_path: Path) -> None:
    """Reconstruit entièrement l'index : raw/ reste la seule source."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        with con:
            for table in ("task_scores", "speeds", "runs"):
                con.execute(f"DROP TABLE IF EXISTS {table}")
            for stmt in filter(str.strip, _DDL.split(";")):
                con.execute(stmt)
            for r in results:
                f, p, q, d = r["_file"], r["profile"]["content"], r["quality"], r["engine"]["detected"]
                con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    f, r["started_at"], r["status"], r["model"], p["model"]["quant"], p["name"], p["engine"]["name"],
                    d["build"], d["commit"], p["engine"]["backend"], q and q["total"], r["tasks_sha256"],
                    r["peak_memory"]["vram_mb"], r["peak_memory"]["ram_mb"]))
                con.executemany("INSERT INTO speeds VALUES (?,?,?,?,?,?,?,?)", [
                    (f, s["context_size"], s["status"], s["speed_source"], s["pp_tps"], s["tg_tps"], s["ttft_ms"],
                     s["draft_acceptance"]) for s in r["speed"]])
                con.executemany("INSERT INTO task_scores VALUES (?,?,?,?,?)", [
                    (f, t["category"], t["id"], t["score"], t["points"]) for t in (q["tasks"] if q else [])])
    finally:
        con.close()
