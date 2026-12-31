<!-- GÉNÉRÉ par `python -m bench report` : ne pas modifier à la main -->

# Qwen4-35B-A3B

[← Leaderboard](../../README.md#leaderboard)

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
