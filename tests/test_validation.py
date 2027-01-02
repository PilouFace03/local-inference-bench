import pytest

from bench import Rejected, launcher, profile as prof


def _set(data, dotted, value):
    *path, last = dotted.split(".")
    for key in path:
        data = data[key]
    if value is None:
        del data[last]
    else:
        data[last] = value


def test_profil_valide(profile):
    assert prof.validate(profile) == []


@pytest.mark.parametrize("field, value, expected", [
    ("engine", None, "manquant : engine"),
    ("engine.repo", None, "engine.repo"),
    ("engine.version", {}, "build et/ou commit"),
    ("engine.version.commit", "TODO", "TODO à compléter : engine.version.commit"),
    ("engine.backend", "metal", "engine.backend"),
    ("sampling.seed", None, "sampling.seed"),
    ("sampling.penalties.repeat", None, "sampling.penalties.repeat"),
    ("model.files", [{"path": "m.gguf", "sha256": "abc"}], "sha256"),
    ("server_args", ["-m", "{models}/m.gguf"], "-c manquant"),
    ("server_args", ["-m", "{models}/m.gguf", "-c", 4096], "liste non vide de chaînes"),
    ("server_args", ["-m", "{models}/m.gguf", "-c", "4096", "--port", "1"], "--port interdit"),
    ("server_args", ["-m", "{models}/m.gguf", "-c", "4096", "-hf", "a/b"], "-hf interdit"),
    ("server_args", ["-m", "{models}/m.gguf", "-c", "4096", "-md", "{models}/d.gguf"], "ne serait pas vérifié"),
    ("bench.context_sizes_for_speed", [8192], "dépasse -c"),
    ("bench.repeat", 3, "champ inconnu"),
])
def test_profil_rejete(profile, field, value, expected):
    _set(profile, field, value)
    assert expected in "\n".join(prof.validate(profile))


def test_profil_incomplet(profile, write_profile):
    profile["engine"]["version"]["commit"] = "TODO"
    path = write_profile(profile)
    with pytest.raises(prof.Incomplete):
        prof.load(path)
    assert prof.load(path, allow_todo=True)["name"] == "test"


def test_mainline_sans_repo(profile):
    profile["engine"].update(flavor="mainline")
    del profile["engine"]["repo"]
    assert prof.validate(profile) == []


@pytest.mark.parametrize("text, build, commit", [
    ("version: 1.2.0-dev (build 13863, commit 13deddeab)\nbuilt with GNU 11.4.0", 13863, "13deddeab"),  # b13863 réel
    ("version: 0.8.0-dev (build 1, commit 0a9a073)\nbuilt with GNU 14.2.0", 1, "0a9a073"),  # Avalon réel
    ("version: 6123 (abcdef01)\nbuilt with cc", 6123, "abcdef01"),
    ("b13863-13deddeab", 13863, "13deddeab"),
    ("MonFork v2 commit: deadbeef12", None, "deadbeef12"),
    ("version: 0.8.0-dev (build 0, commit unknown)", None, None),
])
def test_parse_version(text, build, commit):
    assert launcher.parse_version(text) == {"build": build, "commit": commit}


@pytest.mark.skipif(launcher.WINDOWS, reason="script POSIX")
def test_binaire_muet(tmp_path):
    exe = tmp_path / "llama-server"
    exe.write_text("#!/bin/sh\nexit 53\n")
    exe.chmod(0o755)
    with pytest.raises(Rejected, match="DLL"):
        launcher._probe(str(exe), "--version", None)


def test_version_identique():
    launcher.check_version({"commit": "0a9a0737285229"}, {"build": 1, "commit": "0a9a073"}, "t")
    launcher.check_version({"build": "b6123"}, {"build": 6123, "commit": None}, "t")


@pytest.mark.parametrize("expected, detected", [
    ({"commit": "0a9a073"}, {"build": 1, "commit": "1e9a6d4"}),
    ({"build": "b6123"}, {"build": 6124, "commit": None}),
    ({"build": "b6123", "commit": "0a9a073"}, {"build": 6124, "commit": "0a9a073"}),
    ({"commit": "0a9a073"}, {"build": 58, "commit": None}),  # rien de comparable
    ({"build": "b6123"}, {"build": None, "commit": None}),
])
def test_version_rejetee(expected, detected):
    with pytest.raises(Rejected):
        launcher.check_version(expected, detected, "t")


def test_backend():
    devices = launcher.parse_devices("Available devices:\n  Vulkan0: AMD Radeon RX 9070 XT (16304 MiB, 15000 MiB free)\n")
    assert launcher.check_backend("vulkan", devices) is True
    assert launcher.check_backend("vulkan", None) is None
    with pytest.raises(Rejected):
        launcher.check_backend("rocm", devices)
    assert launcher.check_backend("cpu", launcher.parse_devices("Available devices:\n  (none)\n")) is True


def test_sha_calcule_si_absent(profile, bench_dir, sha):
    assert launcher.check_files(profile, bench_dir / "models") == [
        {"path": "m.gguf", "size": 12, "sha256": sha, "sha256_source": "computed"}]


def test_sha_verifie_ou_rejete(profile, bench_dir, sha):
    profile["model"]["files"][0]["sha256"] = sha
    assert launcher.check_files(profile, bench_dir / "models")[0]["sha256_source"] == "verified"
    profile["model"]["files"][0]["sha256"] = "0" * 64
    with pytest.raises(Rejected, match="sha256 différent"):
        launcher.check_files(profile, bench_dir / "models")


def test_cache_sha(bench_dir, monkeypatch):
    f = bench_dir / "models" / "m.gguf"
    first = launcher.sha256_file(f)
    real = launcher.hashlib.sha256
    monkeypatch.setattr(launcher.hashlib, "sha256", lambda *a: pytest.fail("re-hash inutile"))
    assert launcher.sha256_file(f) == first
    monkeypatch.setattr(launcher.hashlib, "sha256", real)
    f.write_bytes(b"autre contenu")
    assert launcher.sha256_file(f) != first


def test_attach_distant_refuse():
    launcher.check_attach_url("http://127.0.0.1:8080")
    with pytest.raises(Rejected):
        launcher.check_attach_url("http://192.168.1.20:8080")


def test_props(profile, bench_dir):
    models = bench_dir / "models"
    good = {"build_info": "b58-0a9a073", "model_path": str(models / "m.gguf"),
            "default_generation_settings": {"n_ctx": 4096}}
    assert launcher.check_running(profile, good, models, True)["commit"] == "0a9a073"
    for change in ({"build_info": "b58-1e9a6d4"}, {"build_info": ""}, {"model_path": str(models / "x.gguf")},
                   {"default_generation_settings": {"n_ctx": 2048}}):
        with pytest.raises(Rejected):
            launcher.check_running(profile, {**good, **change}, models, True)
    with pytest.raises(Rejected):
        launcher.check_running(profile, None, models, True)
    assert launcher.check_running(profile, None, models, False) is None  # --version a déjà fait foi
