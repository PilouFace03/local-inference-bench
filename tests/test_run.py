"""Runs complets contre un faux llama-server, plus la mesure de vitesse et les rapports."""
import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import FAKE

from bench import ROOT, __main__ as cli, collector, db, grader, report

pytestmark = pytest.mark.skipif(os.name == "nt", reason="le faux serveur est un script exécutable POSIX")


@pytest.fixture
def run(bench_dir, write_profile, monkeypatch):
    # une épreuve suffit : la notation est testée ailleurs
    tasks = [t for t in grader.load_tasks()[0] if t["id"] == "pattes-ferme"]
    monkeypatch.setattr(grader, "load_tasks", lambda: (tasks, "0" * 64))

    def go(profile, mode="normal", extra=()):
        monkeypatch.setenv("FAKE_MODE", mode)
        code = cli.main(["run", str(write_profile(profile)), "--binary", str(FAKE), "--results", str(bench_dir / "r"),
                         "--models-dir", str(bench_dir / "models"), *extra])
        files = list((bench_dir / "r").rglob("*.json"))
        return code, json.loads(files[0].read_text()) if files else None
    return go


def test_run_complet(run, profile, bench_dir, sha):
    code, r = run(profile)
    assert code == 0 and r["status"] == "ok"
    assert r["engine"]["detected"]["commit"] == "0a9a073" and r["engine"]["backend_verified"] is True
    assert r["model_files"][0]["sha256"] == sha
    assert [s["speed_source"] for s in r["speed"]] == ["server", "server"]
    assert r["speed"][0]["tg_tps"] == 50 and r["speed"][0]["draft_acceptance"] == 0.6
    assert r["speed"][1]["runs"][0]["prompt_tokens"] <= 4096
    attempt = r["quality"]["tasks"][0]["attempts"][0]
    assert attempt["answer"] == "Réponse : 52" and attempt["reasoning"] == "Réponse : 7"
    assert r["quality"]["categories"]["math"]["score"] == 20
    assert str(bench_dir) not in json.dumps(r)  # aucun chemin personnel


def test_mesure_client_si_pas_de_timings(run, profile):
    code, r = run(profile, "no_timings")
    assert code == 0
    assert {s["speed_source"] for s in r["speed"]} == {"client"}
    assert r["speed"][0]["tg_tps"] > 0


@pytest.mark.parametrize("change", ["commit", "sha", "backend"])
def test_rejet_sans_ecriture(run, profile, bench_dir, monkeypatch, change):
    if change == "commit":
        monkeypatch.setenv("FAKE_COMMIT", "1e9a6d4")
    elif change == "sha":
        profile["model"]["files"][0]["sha256"] = "0" * 64
    else:
        profile["engine"]["backend"] = "rocm"
    code, r = run(profile)
    assert code == 2 and r is None and not (bench_dir / "r").exists()


def test_oom_au_demarrage_enregistre(run, profile):
    code, r = run(profile, "oom_start")
    assert code == 1 and r["status"] == "failed" and r["quality"] is None
    assert r["failures"][0]["kind"] == "oom"


def test_crash_enregistre_puis_reprise(run, profile):
    code, r = run(profile, "crash_long")
    assert code == 1 and r["status"] == "partial"
    assert [(s["status"], s["error"]) for s in r["speed"]] == [("ok", None), ("failed", "oom")]
    assert r["quality"]["categories"]["math"]["score"] == 20  # serveur relancé


def test_attach(run, profile, bench_dir, monkeypatch):
    model = str(bench_dir / "models" / "m.gguf")
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([sys.executable, str(FAKE), "-m", model, "-c", "4096", "--port", str(port)])
    try:
        import time
        import requests
        for _ in range(100):
            try:
                requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
                break
            except requests.ConnectionError:
                time.sleep(0.05)
        code, r = run(profile, extra=["--attach", f"http://127.0.0.1:{port}"])
        assert code == 0 and r["launch_mode"] == "attach" and r["engine"]["detected"]["source"] == "/props"
        assert p.poll() is None  # un serveur attaché n'est jamais arrêté
    finally:
        p.kill()
        p.wait()


def _response(**kw):
    return {"content": "a b c", "reasoning": "", "ttft_ms": 500.0, "decode_s": 2.0, "timings": None, "usage": None, **kw}


def test_vitesse_source():
    usage = {"prompt_tokens": 100, "completion_tokens": 21}
    server = collector.speed_from(_response(usage=usage, timings={"prompt_per_second": 900, "predicted_per_second": 40}))
    assert (server["speed_source"], server["tg_tps"]) == ("server", 40)
    client = collector.speed_from(_response(usage=usage))
    assert (client["speed_source"], client["pp_tps"], client["tg_tps"]) == ("client", 200, 10)
    counted = collector.speed_from(_response(prompt="x " * 50), lambda text: len(text.split()))
    assert (counted["prompt_tokens"], counted["gen_tokens"]) == (50, 3)
    with pytest.raises(collector.RequestFailed):
        collector.speed_from(_response())


def test_schema_est_un_json_schema_valide(run, profile):
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(db.SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    _, r = run(profile)
    validator = jsonschema.Draft202012Validator(schema)
    assert not list(validator.iter_errors(r)) and not db.validate_result(r)
    r["speed"][0]["tg_tps"] = "vite"
    del r["hardware"]
    assert len(list(validator.iter_errors(r))) == len(db.validate_result(r)) == 2


def test_rapport_idempotent(run, profile, bench_dir):
    _, r = run(profile)
    root = bench_dir / "depot"
    raw = root / "benchmarks" / "results" / "raw"
    shutil.copytree(bench_dir / "r" / "raw", raw)
    (root / "README.md").write_text(f"avant\n{report.BEGIN}\nvieux\n{report.END}\naprès\n", encoding="utf-8")
    assert len(report.generate(root)) == 2
    assert report.generate(root) == []
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("avant\n") and readme.endswith("après\n") and "50.0 @4k" in readme
    assert "$MODELS_DIR/m.gguf" in (root / "models" / "Modele" / "README.md").read_text(encoding="utf-8")
    f = next(raw.glob("*.json"))
    f.write_text(f.read_text().replace('"ok"', '"partial"', 1))
    with pytest.raises(ValueError, match="modifié"):
        report.generate(root)


def test_depot_valide():
    assert cli.main(["validate"]) == 0
    assert ROOT.joinpath("README.md").read_text(encoding="utf-8").count(report.BEGIN) == 1
