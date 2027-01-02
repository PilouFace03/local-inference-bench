from pathlib import Path

import pytest
import yaml

from bench import collector, grader

TASKS = {f"{t['category']}/{t['id']}": t for t in grader.load_tasks()[0]}
REFERENCES = yaml.safe_load(Path(__file__).with_name("reference_answers.yaml").read_text(encoding="utf-8"))
needs_pwsh = pytest.mark.skipif(not collector.powershell(), reason="PowerShell absent")


def _params():
    for tid, t in TASKS.items():
        ps = t["grading"] == "script" and t["expected"]["language"] == "powershell"
        yield pytest.param(tid, marks=[needs_pwsh] if ps else [])


@pytest.mark.parametrize("tid", list(_params()))
def test_reponse_de_reference(tid):
    """Chaque épreuve est faisable (bonne réponse = 1) et discriminante (mauvaise < 1)."""
    ref = REFERENCES[tid]
    ratio, detail = grader.grade(TASKS[tid], ref["good"])
    assert ratio == 1.0, detail
    assert grader.grade(TASKS[tid], ref["bad"])[0] < 1.0


def test_jeu_complet():
    assert sum(grader.WEIGHTS.values()) == 100
    assert set(REFERENCES) == set(TASKS)
    for cat in grader.WEIGHTS:
        assert 3 <= sum(t["category"] == cat for t in TASKS.values()) <= 5


@pytest.mark.parametrize("text, value", [
    ("Réponse : 52", 52), ("**Réponse :** 52 pattes", 52), ("Réponse : 5×4 + 12 + 20 = 52", 52),
    ("Réponse : 1 250,5 €", 1250.5), ("Réponse : 1\u202f840", 1840), ("Réponse : $\\boxed{52}$", 52),
    ("Réponse : 7\nJe corrige.\nRéponse : 52", 52), ("52", 52),
    ("1. Le premier jour, il monte de 5 mètres", None),  # réponse tronquée réelle
    ("aucune idée", None),
])
def test_nombre(text, value):
    assert grader.extract_number(text) == value


@pytest.mark.parametrize("answer, ratio", [
    ("Réponse : C", 1), ("Réponse : C) Charles Baudelaire", 1), ("**Réponse : Baudelaire**", 1), ("C", 1),
    ("Réponse : B", 0), ("C'est difficile à dire", 0), ("Réponse : C ou B", 0),
])
def test_qcm(answer, ratio):
    assert grader.grade(TASKS["general/fleurs-du-mal"], answer)[0] == ratio


@pytest.mark.parametrize("answer, ratio", [
    ("<think>Réponse : 7</think>\nRéponse : 52", 1),
    ("<think>Réponse : 52</think>\nRéponse : 7", 0),
    ("bla bla Réponse : 7</think>Réponse : 52", 1),
    ("<think>Réponse : 52", 0),  # raisonnement jamais terminé : pas de réponse finale
    ("", 0),
])
def test_raisonnement_ignore(answer, ratio):
    assert grader.grade(TASKS["math/pattes-ferme"], answer)[0] == ratio


def test_longueur_max():
    good = REFERENCES["summary/journal-sqlite"]["good"]
    ratio, _ = grader.grade(TASKS["summary/journal-sqlite"], good + " mot" * 140)
    assert ratio < 0.6


def _script(code, test, lang="python", timeout=5):
    return grader.grade_script({"language": lang, "timeout_s": timeout, "tests": [test]}, f"```{lang}\n{code}\n```")


def test_script_timeout():
    ratio, detail = _script("while True: pass", {"stdout": ""}, timeout=1)
    assert ratio == 0 and "timeout" in detail["tests"][0]["error"]


def test_script_code_retour():
    assert _script("print('ok'); raise SystemExit(3)", {"stdout": "ok"})[0] == 0


def test_script_reseau_refuse():
    assert "réseau" in _script("import socket\nprint('ok')", {"stdout": "ok"})[1]["error"]


@pytest.mark.skipif(grader.sandbox() == "static", reason="ni bwrap ni unshare")
def test_script_reseau_coupe():
    # contourne le filtre statique : seul le bac à sable l'arrête
    code = ("s = __import__('soc' + 'ket')\ntry:\n    s.create_connection(('1.1.1.1', 53), 2); print('ouvert')\n"
            "except OSError: print('coupe')")
    assert _script(code, {"stdout": "coupe"})[0] == 1


def test_choix_du_bloc_de_code():
    answer = "```bash\npython x.py\n```\n```python\nprint(1)\n```\nAutre\n```\ntexte\n```"
    assert grader.extract_code(answer, "python") == "print(1)\n"
    assert grader.extract_code("pas de code", "python") is None


def test_total():
    rows = [{"category": c, "points": 2, "score": 2} for c in grader.WEIGHTS]
    assert grader.aggregate(rows)["total"] == 100
    rows[0]["score"] = 1
    assert grader.aggregate(rows)["total"] == 90
