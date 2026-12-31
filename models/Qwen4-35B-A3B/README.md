<!-- GÉNÉRÉ par `python -m bench report` : ne pas modifier à la main -->

# Qwen4-35B-A3B

[← Leaderboard](../../README.md#leaderboard)

## qwen4-35b-a3b-avalon-rocm-128k (à compléter)

Qwen4-35B-A3B Avalon-IQ4K sur Avalon (ROCm), 128k de contexte, cache d'experts en VRAM et MTP, RX 9070 XT 16 Go et 32 Go de DDR5.

- Moteur : [Avalon](https://github.com/freriadoc/Avalon) `TODO` (fork), rocm, windows
- Poids : [freriadoc/Qwen4-35B-A3B-Avalon-GGUF](https://huggingface.co/freriadoc/Qwen4-35B-A3B-Avalon-GGUF), Avalon-IQ4K
  - `Qwen4-35B-A3B-Avalon-IQ4K-00001-of-00003.gguf` (sha256 `c0303b387c21db53abca98002972ff951acb18919fa50de6d0b63192306ce43e`)
  - `Qwen4-35B-A3B-Avalon-IQ4K-00002-of-00003.gguf` (sha256 `3a9d43694553d5f8387c5371fbd3201884fb40743da6c96d79d4767cb62b9974`)
  - `Qwen4-35B-A3B-Avalon-IQ4K-00003-of-00003.gguf` (sha256 `64f04f06dd21fc75b09204a581c1026139f8cc99361e0a4e12ab426367155c8f`)
  - `mtp-Qwen4-35B-A3B-shared-Q8_0.gguf` (sha256 `f2dfb3d4d82b4c588977668d2aad666499a03c26b95282608bf66489fd3d78a3`)

```powershell
$env:MODELS_DIR = "C:\chemin\vers\les\gguf"
$env:GGML_CUDA_MOE_PIN = '0'
$env:GGML_CUDA_MOE_HOSTED_THREADS = '2'
llama-server `
  -m "$env:MODELS_DIR/Qwen4-35B-A3B-Avalon-IQ4K-00001-of-00003.gguf" `
  -md "$env:MODELS_DIR/mtp-Qwen4-35B-A3B-shared-Q8_0.gguf" `
  --fit-target 1200 `
  --load-mode mmap `
  --lazy-mode on `
  -t 8 `
  -tb 16 `
  -b 4096 `
  -ub 4096 `
  -c 131072 `
  -fa on `
  -ctk q8_0 `
  -ctv q4_0 `
  -ctkd q8_0 `
  -ctvd q4_0 `
  --spec-type draft-mtp `
  --spec-draft-n-max 3 `
  --spec-draft-p-min 0.45 `
  -np 1 `
  --cache-ram 0 `
  --slot-prompt-similarity 0.50 `
  --jinja `
  --reasoning on `
  --no-reasoning-preserve
```

## qwen4-35b-a3b-avalon-128k (pas encore mesuré)

Qwen4-35B-A3B UD-IQ4_XS sur Avalon (Vulkan), 128k de contexte, RX 9070 XT 16 Go et 32 Go de DDR5. Point de départ non réglé, sans MTP.

- Moteur : [Avalon](https://github.com/freriadoc/Avalon) `0a9a0737285229f7a0373dad2b3cd1123cee0395` (fork), vulkan, windows
- Poids : [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF), UD-IQ4_XS
  - `UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf` (sha256 `9ac1d6d207656af457571f7acd06896f0af1a71c40cd14ea1c99d2c1d2bd1832`)
  - `UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf` (sha256 `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4`)

```powershell
$env:MODELS_DIR = "C:\chemin\vers\les\gguf"
llama-server `
  -m "$env:MODELS_DIR/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" `
  -c 131072 `
  -b 2048 `
  -ub 2048 `
  -fa on `
  -ctk q8_0 `
  -ctv q8_0 `
  --fit on `
  --moe-cache off `
  --parallel 1 `
  --jinja
```

## qwen4-35b-a3b-llamacpp-vulkan-128k (pas encore mesuré)

Qwen4-35B-A3B UD-IQ4_XS sur llama.cpp mainline (Vulkan), 128k de contexte, cache d'experts en VRAM et MTP, RX 9070 XT 16 Go et 32 Go de DDR5. Réglé au plus près des 16 Go : fermer les programmes qui occupent la VRAM.

- Moteur : [llama.cpp](https://github.com/ggml-org/llama.cpp) `b13171` `88405c1af` (mainline), vulkan, windows
- Poids : [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF), UD-IQ4_XS
  - `Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf` (sha256 `9ac1d6d207656af457571f7acd06896f0af1a71c40cd14ea1c99d2c1d2bd1832`)
  - `Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf` (sha256 `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4`)

```powershell
$env:MODELS_DIR = "C:\chemin\vers\les\gguf"
llama-server `
  -m "$env:MODELS_DIR/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" `
  -dev Vulkan0 `
  -fit off `
  -ot per_layer_token_embd=CPU `
  --load-mode mmap `
  --lazy-mode on `
  -ngl 99 `
  --n-cpu-moe 29 `
  --moe-cache-mib 5200 `
  --moe-cache-cpu-share 0.0 `
  -t 8 `
  -tb 16 `
  -b 2048 `
  -ub 1024 `
  -c 131072 `
  -fa on `
  -ctk q8_0 `
  -ctv q4_0 `
  -ctkd q8_0 `
  -ctvd q4_0 `
  --spec-type draft-mtp `
  --spec-draft-n-max 3 `
  --spec-draft-p-min 0.45 `
  -np 1 `
  --cache-ram 1024 `
  --slot-prompt-similarity 0.50 `
  --jinja `
  --reasoning on `
  --no-reasoning-preserve
```
