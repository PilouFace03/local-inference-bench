"""CLI : python -m bench run | report | validate | hash"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

from . import ROOT, Rejected, __version__, collector, db, grader, launcher, profile as prof, report

MAX_CONSECUTIVE_FAILURES = 3


def say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


class Run:
    """Un run vérifié. Les pannes sont enregistrées, jamais masquées."""

    def __init__(self, profile: dict, server: launcher.Server):
        self.profile, self.server = profile, server
        self.failures: list[dict] = []
        self.dead = False
        self.consecutive = 0

    def fail(self, stage: str, kind: str, message: str) -> str:
        if kind == "connection":
            self.server.settle()
        log = self.server.log_tail()
        # le journal d'un serveur resté debout peut citer une allocation ratée puis contournée
        if launcher.is_oom(message) or kind in ("connection", "startup") and launcher.is_oom(log):
            kind = "oom"
        elif kind == "connection" and not self.server.alive():
            kind = "crash"
        self.failures.append({"stage": stage, "kind": kind, "message": message, "log_tail": log})
        say(f"  ÉCHEC {stage} [{kind}] {message}")
        return kind

    def start(self) -> bool:
        if self.server.attached:
            return True
        say("Lancement de llama-server…")
        try:
            self.server.start()
            return True
        except RuntimeError as e:
            self.fail("startup", "startup", str(e))
            self.dead = True
            return False

    def request(self, stage: str, fn):
        """(résultat, None) ou (None, type d'échec). Relance le serveur s'il est tombé."""
        if self.dead:
            return None, "skipped"
        try:
            out = fn()
            self.consecutive = 0
            return out, None
        except collector.RequestFailed as e:
            kind = self.fail(stage, e.kind, str(e))
            self.consecutive += 1
            if self.consecutive >= MAX_CONSECUTIVE_FAILURES:
                self.dead = True
                self.fail("run", "aborted", f"{self.consecutive} échecs consécutifs : le reste est compté en échec")
            elif e.kind in ("timeout", "connection") or not self.server.alive():
                # après un timeout, le serveur peut encore générer et fausser la mesure suivante
                if self.server.attached:
                    self.dead = not self.server.alive()
                else:
                    self.server.stop()
                    self.start()
            return None, kind

    def speed(self) -> list[dict]:
        b, out = self.profile["bench"], []
        n_ctx = launcher.props_n_ctx(self.server.props())
        self.request("warmup", lambda: collector.chat(self.server.url, "Bonjour", self.timeout, max_tokens=16))
        for size in b["context_sizes_for_speed"]:
            say(f"Vitesse @{size}…")
            if n_ctx and size > n_ctx + 256:
                kind = self.fail(f"speed@{size}", "context", f"contexte du serveur : {n_ctx}")
                row = None
            else:
                row, kind = self.request(f"speed@{size}", lambda: collector.measure_speed(
                    self.server.url, size, b["repeats"], self.profile["sampling"]["seed"], self.timeout))
            if row:
                say(f"  pp {row['pp_tps']:.1f} tok/s · tg {row['tg_tps']:.1f} tok/s · source {row['speed_source']}")
            out.append(row or {"context_size": size, "status": "failed", "speed_source": None, "pp_tps": None,
                               "tg_tps": None, "ttft_ms": None, "draft_acceptance": None, "error": kind, "runs": []})
        return out

    def quality(self, tasks: list[dict]) -> dict:
        b, rows = self.profile["bench"], []
        params = {**collector.sampling_payload(self.profile), "max_tokens": b.get("max_tokens", 8192)}
        for t in tasks:
            attempts = []
            for i in range(b["repeats"]):
                r, kind = self.request(f"{t['category']}/{t['id']}#{i + 1}", lambda: collector.chat(
                    self.server.url, t["prompt"], self.timeout, **params))
                ratio, detail = grader.grade(t, r["content"]) if r else (0.0, {"error": kind})
                attempts.append({"ratio": round(ratio, 4), "detail": detail, "error": kind,
                                 "answer": r and r["content"], "reasoning": r and r["reasoning"],
                                 "finish_reason": r and r["finish_reason"], "timings": r and r["timings"]})
            score = t["points"] * sum(a["ratio"] for a in attempts) / len(attempts)
            rows.append({"id": t["id"], "category": t["category"], "points": t["points"],
                         "score": round(score, 4), "attempts": attempts})
            say(f"  {t['category']}/{t['id']} : {score:.2f}/{t['points']}")
        return {**grader.aggregate(rows), "tasks": rows}

    @property
    def timeout(self) -> float:
        return self.profile["bench"].get("request_timeout_s", 1800)


def scrub(node, replacements: dict[str, str]):
    """Retire les chemins personnels : les résultats sont publics."""
    if isinstance(node, dict):
        return {k: scrub(v, replacements) for k, v in node.items()}
    if isinstance(node, list):
        return [scrub(v, replacements) for v in node]
    if isinstance(node, str):
        for old, new in replacements.items():
            node = node.replace(old, new)
    return node


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cmd_run(a) -> int:
    profile = prof.load(a.profile)
    name = prof.model_name(profile)
    here = "windows" if os.name == "nt" else "linux"
    if profile["engine"]["os"] != here:
        raise Rejected(f"profil prévu pour {profile['engine']['os']}, machine sous {here}")
    tasks, tasks_sha = grader.load_tasks()
    environment = grader.preflight(tasks)
    if environment["sandbox"] == "static":
        say("Attention : ni bwrap ni unshare ici. Le code écrit par le modèle tournera sous votre compte, "
            "sans blocage réseau réel (voir README, « Sécurité »).")
    models_dir = Path(a.models_dir or os.environ.get("BENCH_MODELS_DIR") or ".").expanduser().resolve()

    if a.attach:
        launcher.check_attach_url(a.attach)
        server = launcher.Server(a.attach)
        if not server.alive():
            raise Rejected(f"aucun serveur prêt sur {a.attach}")
        # contrôle rapide avant les empreintes, qui prennent des minutes
        identity = {"detected": launcher.check_running(profile, server.props(), models_dir, True),
                    "devices": None, "backend_verified": None}
    else:
        binary = launcher.resolve_binary(profile, a.binary)
        identity = launcher.identify_binary(profile, binary)
        server = launcher.Server.from_profile(profile, binary, models_dir, a.port)
    say("Empreintes sha256 des GGUF…")
    files = launcher.check_files(profile, models_dir)

    hardware = collector.detect_hardware()
    started, run = now(), Run(profile, server)
    try:
        with collector.MemorySampler(server) as memory:
            ok = run.start()
            if ok and not a.attach:
                launcher.check_running(profile, server.props(), models_dir, False)
            speed = run.speed() if ok else []
            quality = run.quality(tasks) if ok and not run.dead else None
    finally:
        server.stop()

    usable = quality is not None or any(s["status"] == "ok" for s in speed)
    result = {
        "schema_version": 1, "bench_version": __version__, "started_at": started, "finished_at": now(),
        "status": "failed" if not usable else "partial" if run.failures else "ok",
        "launch_mode": "attach" if a.attach else "launch", "model": name,
        "profile": {"name": profile["name"], "sha256": prof.file_sha256(a.profile), "content": profile},
        "engine": identity, "model_files": files, "hardware": hardware, "tasks_sha256": tasks_sha,
        "environment": environment, "speed": speed, "quality": quality,
        "peak_memory": memory.result(), "failures": run.failures,
    }
    # du plus précis au plus général
    paths = {str(models_dir): "{models}", str(ROOT): "{bench}", str(Path.home()): "~"}
    paths = {k: v for k, v in paths.items() if len(k) > 3}
    paths |= {k.replace("\\", "\\\\"): v for k, v in paths.items()}
    out = db.write_raw(scrub(result, paths), name, a.results / "raw")
    say(f"Résultat : {out}")
    if a.results == db.RESULTS:
        report.generate()
    else:
        db.rebuild(db.load_raw(a.results / "raw"), a.results / "bench.sqlite")
    print(report.headline(result))
    return 0 if result["status"] == "ok" else 1


def cmd_report(a) -> int:
    for path in report.generate():
        say(f"mis à jour : {path.relative_to(ROOT)}")
    return 0


def cmd_validate(a) -> int:
    paths = a.profiles or sorted((ROOT / "profiles").rglob("*.yaml"))
    bad = 0
    for p in paths:
        try:
            prof.load(p)
            print(f"ok      {p}")
        except prof.Incomplete as e:
            bad += bool(a.profiles)  # demandé explicitement : ce profil ne peut pas tourner
            print(f"À FINIR {e}")
        except Rejected as e:
            bad += 1
            print(f"REJETÉ  {e}")
    if not a.profiles:
        tasks, digest = grader.load_tasks()
        print(f"ok      {len(tasks)} épreuves (jeu {digest[:8]})")
        print(f"ok      {len(db.load_raw(db.RESULTS / 'raw'))} résultat(s)")
    return 1 if bad else 0


def cmd_hash(a) -> int:
    for f in a.files:
        if not f.is_file():
            raise Rejected(f"fichier introuvable : {f}")
        print(f'- path: "{f.name}"\n  sha256: "{launcher.sha256_file(f)}"')
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # console Windows non UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="python -m bench", description=__doc__)
    sub = p.add_subparsers(required=True)
    r = sub.add_parser("run", help="vérifie le profil, mesure, note et enregistre")
    r.add_argument("profile", type=Path)
    r.add_argument("--attach", metavar="URL", help="serveur local déjà lancé, ex. http://127.0.0.1:8080")
    r.add_argument("--models-dir", help="dossier des GGUF, remplace {models} (défaut : $BENCH_MODELS_DIR)")
    r.add_argument("--binary", help="llama-server à utiliser (défaut : $BENCH_LLAMA_SERVER, puis le profil)")
    r.add_argument("--port", type=int)
    r.add_argument("--results", type=Path, default=db.RESULTS, help="autre dossier de résultats (essais)")
    r.set_defaults(fn=cmd_run)
    sub.add_parser("report", help="régénère SQLite et les README depuis raw/").set_defaults(fn=cmd_report)
    v = sub.add_parser("validate", help="valide des profils (tout le dépôt sans argument)")
    v.add_argument("profiles", nargs="*", type=Path)
    v.set_defaults(fn=cmd_validate)
    h = sub.add_parser("hash", help="sha256 de GGUF, au format du profil")
    h.add_argument("files", nargs="+", type=Path)
    h.set_defaults(fn=cmd_hash)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except Rejected as e:
        say(f"REJETÉ : {e}\nRien n'a été écrit.")
        return 2
    except KeyboardInterrupt:
        say("Interrompu : rien n'a été écrit.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
