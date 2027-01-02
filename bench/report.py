"""README générés, uniquement à partir de results/raw/ et des profils."""
from __future__ import annotations

import re
import shlex
from collections import defaultdict
from pathlib import Path

from . import ROOT, db, profile as prof

BEGIN, END = "<!-- BEGIN LEADERBOARD -->", "<!-- END LEADERBOARD -->"
GENERATED = "<!-- GÉNÉRÉ par `python -m bench report` : ne pas modifier à la main -->"


def _num(v, digits=1) -> str:
    return "—" if v is None else f"{v:.{digits}f}"


def _ctx(n: int) -> str:
    return f"{n // 1024}k" if n % 1024 == 0 else str(n)


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], rows: list[list]) -> str:
    return "\n".join("| " + " | ".join(map(_cell, r)) + " |" for r in [header, ["---"] * len(header), *rows])


def best_speed(result: dict) -> dict | None:
    """Vitesse au plus grand contexte mesuré."""
    ok = [s for s in result["speed"] if s["status"] == "ok"]
    return max(ok, key=lambda s: s["context_size"]) if ok else None


def _version(result: dict) -> str:
    d, want = result["engine"]["detected"], result["profile"]["content"]["engine"]["version"]
    commit = d["commit"] or want.get("commit")
    if result["profile"]["content"]["engine"]["flavor"] == "fork" and commit:
        return commit[:8]
    return f"b{d['build']}" if d["build"] is not None else (commit or "?")[:8]


def headline(result: dict) -> str:
    p, q, s = result["profile"]["content"], result["quality"], best_speed(result)
    return " · ".join([
        f"{result['model']} {p['model']['quant']}", f"{p['engine']['name']} {_version(result)}",
        p["engine"]["backend"].upper() if p["engine"]["backend"] != "vulkan" else "Vulkan",
        f"{q['total']:.0f}/100" if q else "score : échec",
        f"{s['tg_tps']:.0f} tok/s @{_ctx(s['context_size'])}" if s else "vitesse : échec"])


def _rank(result: dict):
    s = best_speed(result)
    return (-(result["quality"]["total"] if result["quality"] else -1), -(s["tg_tps"] if s else 0), result["_file"])


def _gpu(result: dict) -> str:
    return ", ".join(g["name"] for g in result["hardware"].get("gpus") or []) or "—"


def leaderboard(results: list[dict]) -> str:
    done = sorted((r for r in results if r["status"] != "failed"), key=_rank)
    failed = [r for r in results if r["status"] == "failed"]
    if not results:
        return "*Aucun résultat pour l'instant.*"
    parts = []
    if done:
        rows = []
        for i, r in enumerate(done, 1):
            p, s = r["profile"]["content"], best_speed(r)
            rows.append([
                i, f"[{r['model']}](models/{db.slug(r['model'])}/README.md)", p["model"]["quant"],
                f"{p['engine']['name']} {_version(r)}", p["engine"]["backend"], _gpu(r),
                (f"{r['quality']['total']:.1f}" if r["quality"] else "—") + (" ⚠" if r["status"] == "partial" else ""),
                f"{s['tg_tps']:.1f} @{_ctx(s['context_size'])}" if s else "—",
                {"server": "serveur", "client": "client"}[s["speed_source"]] if s else "—",
                _num((r["peak_memory"]["vram_mb"] or 0) / 1024 or None), r["tasks_sha256"][:8],
                f"[json](benchmarks/results/raw/{r['_file']})"])
        parts.append(_table(["#", "Modèle", "Quant", "Moteur", "Backend", "GPU", "Score /100", "tg tok/s",
                             "Source vitesse", "VRAM pic (Gio)", "Épreuves", "Détail"], rows))
        if any(r["status"] == "partial" for r in done):
            parts.append("⚠ run partiel : au moins une mesure a échoué, voir le détail.")
        if len({r["tasks_sha256"] for r in done}) > 1:
            parts.append("Les scores ne se comparent qu'entre lignes de même colonne « Épreuves ».")
    if failed:
        parts.append("Runs échoués :\n\n" + "\n".join(
            f"- {r['model']} · {r['profile']['name']} : {', '.join(sorted({f['kind'] for f in r['failures']}))} "
            f"([json](benchmarks/results/raw/{r['_file']}))" for r in failed))
    return "\n\n".join(parts)


def command(profile: dict) -> str:
    """Commande copiable, un flag par ligne."""
    eng, linux = profile["engine"], profile["engine"]["os"] == "linux"
    quote = shlex.quote if linux else lambda a: a if re.fullmatch(r"[\w./:=,+-]+", a) else "'" + a.replace("'", "''") + "'"

    def arg(a: str) -> str:
        if "{models}" in a:
            return '"' + a.replace("{models}", "$MODELS_DIR" if linux else "$env:MODELS_DIR") + '"'
        return quote(a)

    lines: list[str] = []
    for a in profile["server_args"]:
        if lines and not re.match(r"--?[A-Za-z]", a):
            lines[-1] += " " + arg(a)
        else:
            lines.append(arg(a))
    env = {k: str(v) for k, v in (eng.get("env") or {}).items()}
    binary = Path(eng["binary"]).name
    if linux:
        setup = ['export MODELS_DIR="/chemin/vers/les/gguf"'] + [f"export {k}={quote(v)}" for k, v in env.items()]
        return "```bash\n" + "\n".join(setup) + "\n" + " \\\n  ".join([binary, *lines]) + "\n```"
    setup = ['$env:MODELS_DIR = "C:\\chemin\\vers\\les\\gguf"'] + [f"$env:{k} = '{v}'" for k, v in env.items()]
    return "```powershell\n" + "\n".join(setup) + "\n" + " `\n  ".join([binary, *lines]) + "\n```"


def _engine_line(eng: dict) -> str:
    name = f"[{eng['name']}]({eng['repo']})" if eng.get("repo") else eng["name"]
    version = " ".join(f"`{eng['version'][k]}`" for k in ("build", "commit") if eng["version"].get(k))
    return f"{name} {version} ({'fork' if eng['flavor'] == 'fork' else 'mainline'}), {eng['backend']}, {eng['os']}"


def _config(profile: dict) -> str:
    m = profile["model"]
    files = "\n".join(f"  - `{f['path']}`" + (f" (sha256 `{f['sha256']}`)" if f.get("sha256") else "")
                      for f in m["files"])
    return "\n\n".join([
        f"- Moteur : {_engine_line(profile['engine'])}\n- Poids : [{m['repo']}](https://huggingface.co/{m['repo']}), "
        f"{m['quant']}\n{files}", command(profile)])


def model_page(name: str, results: list[dict], profiles: list[dict]) -> str:
    out = [GENERATED, f"# {name}", "[← Leaderboard](../../README.md#leaderboard)"]
    results = sorted(results, key=_rank)
    for r in results:
        p, q, s = r["profile"]["content"], r["quality"], r["speed"]
        out.append(f"## {headline(r)}")
        hw = r["hardware"]
        out.append(
            f"Profil `{p['name']}`, run du {r['started_at'][:10]}, statut **{r['status']}**, mode {r['launch_mode']}. "
            f"GPU : {_gpu(r)}. CPU : {hw.get('cpu') or '—'}. RAM : {_num(hw.get('ram_gb'), 0)} Go. "
            f"OS : {hw.get('os') or '—'}. "
            f"Pic VRAM : {r['peak_memory']['vram_mb'] or '—'} Mio, RAM : {r['peak_memory']['ram_mb'] or '—'} Mio. "
            f"[JSON brut](../../benchmarks/results/raw/{r['_file']})")
        if s:
            out.append("### Vitesse")
            out.append(_table(["Contexte", "pp tok/s", "tg tok/s", "TTFT (ms)", "Acceptation draft", "Source"], [
                [_ctx(x["context_size"]), _num(x["pp_tps"]), _num(x["tg_tps"]), _num(x["ttft_ms"], 0),
                 "—" if x["draft_acceptance"] is None else f"{x['draft_acceptance']:.0%}", x["speed_source"]]
                if x["status"] == "ok" else [_ctx(x["context_size"]), f"échec : {x['error']}", "", "", "", ""]
                for x in s]))
        if q:
            out.append(f"### Épreuves : {q['total']:.1f}/100")
            out.append(_table(["Catégorie", "Score", "Détail"], [
                [c, f"{v['score']:.1f}/{v['weight']}",
                 ", ".join(f"{t['id']} {t['score']:g}/{t['points']}" for t in q["tasks"] if t["category"] == c)]
                for c, v in q["categories"].items()]))
        if r["failures"]:
            out.append("### Échecs\n\n" + "\n".join(
                f"- `{f['stage']}` : **{f['kind']}**, {_cell(f['message'])}" for f in r["failures"]))
        out += ["### Configuration", _config(p)]
    ran = {r["profile"]["name"] for r in results}
    for p in profiles:
        if p["name"] not in ran:
            out += [f"## {p['name']} ({'à compléter' if any(prof.todos(p)) else 'pas encore mesuré'})", p["description"].strip(), _config(p)]
    return "\n\n".join(out) + "\n"


def _write(path: Path, text: str) -> list[Path]:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return [path]


def generate(root: Path = ROOT) -> list[Path]:
    """Régénère tout ; renvoie les fichiers réellement modifiés."""
    raw = root / "benchmarks" / "results" / "raw"
    results = db.load_raw(raw)
    db.rebuild(results, raw.parent / "bench.sqlite")

    readme = root / "README.md"
    text = readme.read_text(encoding="utf-8")
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError(f"README.md doit contenir une fois {BEGIN} et {END}")
    head, tail = text.split(BEGIN)[0], text.split(END)[1]
    changed = _write(readme, f"{head}{BEGIN}\n{leaderboard(results)}\n{END}{tail}")

    by_model: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
    for r in results:
        by_model[r["model"]][0].append(r)
    for path in sorted((root / "profiles").rglob("*.yaml")):
        p = prof.load(path, allow_todo=True)
        by_model[prof.model_name(p)][1].append(p)
    for name, (runs, profiles) in sorted(by_model.items()):
        changed += _write(root / "models" / db.slug(name) / "README.md", model_page(name, runs, profiles))
    return changed
