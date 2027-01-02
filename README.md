# local-inference-bench

Banc d'essai reproductible de LLM locaux servis par `llama-server`, que ce soit [llama.cpp](https://github.com/ggml-org/llama.cpp) mainline ou un fork. Chaque run donne un score sur 100 et un débit, et chaque configuration se copie telle quelle.

Un résultat n'est enregistré que si le moteur, son backend et les fichiers GGUF correspondent au profil. Sinon le run est rejeté et rien n'est écrit.

## Leaderboard

<!-- BEGIN LEADERBOARD -->
*Aucun résultat pour l'instant.*
<!-- END LEADERBOARD -->

Les commandes complètes sont dans [`models/`](models/).

## Lancer un run

Il faut Python 3.10 ou plus récent, un `llama-server` déjà compilé, les GGUF, et PowerShell pour les épreuves de scripts (`pwsh` sous Linux).

```bash
pip install -r requirements.txt
tools/detect-hardware.sh          # Windows : tools\detect-hardware.ps1
```

Le script affiche le matériel et propose un profil. Ensuite :

```bash
# Linux
benchmarks/run-bench.sh profiles/<famille>/<profil>.yaml --models-dir /chemin/gguf --binary /chemin/llama-server
```

```powershell
# Windows
benchmarks\run-bench.ps1 profiles\hybrid-amd-vulkan\qwen4-35b-a3b-llamacpp-128k.yaml --models-dir D:\gguf --binary D:\llama-cpp\llama-server.exe
```

`--models-dir` remplace `{models}` dans le profil. Les variables `BENCH_MODELS_DIR` et `BENCH_LLAMA_SERVER` évitent de répéter ces deux options.

| Commande | Effet |
|---|---|
| `python -m bench run <profil>` | vérifie, mesure, note, enregistre, régénère les README |
| `python -m bench run <profil> --attach http://127.0.0.1:8080` | utilise un serveur local déjà lancé |
| `python -m bench report` | reconstruit l'index SQLite et les README depuis `results/raw/` |
| `python -m bench validate` | valide les profils, les épreuves et les résultats du dépôt |
| `python -m bench hash <fichier.gguf>` | donne le sha256 au format du profil |

Code de sortie : 0 si tout a réussi, 1 si le résultat enregistré contient des échecs, 2 si le run est rejeté.

### Mode `--attach`

La version, le modèle et la taille de contexte sont lus dans `/props`. S'ils manquent ou diffèrent, le run est rejeté. Les autres flags et le backend du serveur ne sont pas vérifiables ainsi : le résultat porte `launch_mode: attach`. Seul un serveur de la même machine est accepté, car le matériel et les GGUF d'une machine distante ne peuvent pas être contrôlés.

## Lire un résultat

> Modèle et quant · moteur et version · backend · score /100 · débit @contexte

- **Score /100** : qualité des réponses, sans rapport avec la vitesse. Il ne se compare qu'entre lignes de même colonne « Épreuves » (empreinte du jeu d'épreuves).
- **tg tok/s @128k** : vitesse de génération avec un contexte rempli jusqu'à 128k, réponse comprise. Le tableau montre le plus grand contexte mesuré ; la page du modèle montre tous les autres.
- **Source vitesse** : `serveur` vient du champ `timings` de llama-server. `client` est mesuré à l'horloge, faute de `timings`, et reste moins précis.
- **VRAM pic** : mémoire occupée sur toute la carte, bureau et autres programmes compris.
- **⚠** : au moins une mesure a échoué (mémoire insuffisante, crash, délai dépassé). L'échec est décrit dans la page du modèle.

Avec 25 épreuves, un écart de quelques points entre deux modèles n'est pas significatif.

## Méthodologie

### Vérifications avant mesure

1. Le profil est complet et valide, et l'OS est le bon.
2. `llama-server --version` donne le build ou le commit annoncé.
3. `--list-devices` montre bien un périphérique du backend annoncé.
4. Le sha256 de chaque GGUF est calculé. S'il figure dans le profil, il doit être identique. Le calcul est mis en cache par chemin, taille et date de modification.
5. Une fois le serveur lancé, `/props` est comparé au profil.

### Vitesse

Pour chaque taille de contexte, le banc envoie un texte synthétique déterministe, sans cache de prompt, puis génère 256 tokens à température 0. Il retient la médiane des répétitions pour le traitement du prompt (pp), la génération (tg) et le délai du premier token (TTFT). Le taux d'acceptation du modèle brouillon (MTP) est relevé quand le serveur le donne. Comme le texte est artificiel, un gain dû au MTP peut différer sur du texte réel.

### Qualité

| Catégorie | Poids | Notation |
|---|---|---|
| logs : trouver la cause d'une panne | 20 | éléments attendus, par expressions régulières |
| scripts : écrire du Python et du PowerShell | 25 | exécution et comparaison de la sortie |
| summary : résumer un texte technique | 15 | faits obligatoires et longueur maximale |
| translation : français ↔ anglais technique | 10 | termes obligatoires et termes interdits |
| general : culture générale | 10 | QCM ou réponse exacte |
| math : problèmes de logique | 20 | nombre exact |

- Aucun LLM ne juge les réponses : la même réponse reçoit toujours la même note.
- Le raisonnement du modèle est enregistré mais jamais noté. Seule la réponse finale compte.
- Chaque épreuve est répétée `repeats` fois avec la même graine, et le score est la moyenne. Ces répétitions mesurent donc la stabilité du moteur, pas la variété des réponses du modèle.
- `bench.max_tokens` (8192 par défaut) limite raisonnement et réponse réunis. Un raisonnement coupé avant la réponse vaut 0.
- Les logs des épreuves imitent des cas réels, mais ont été écrits pour ce banc.

### Résultats bruts

Chaque run produit un JSON dans `benchmarks/results/raw/`, conforme à [`schemas/result.schema.json`](schemas/result.schema.json). Il contient le profil complet, les empreintes, le matériel, les réponses et les échecs. Le nom du fichier contient l'empreinte de son contenu : une modification ultérieure est détectée. Le dossier personnel de l'utilisateur est retiré des chemins. `bench.sqlite` n'est qu'un index, reconstruit par `report` et non versionné.

## Sécurité

L'épreuve `scripts` **exécute du code écrit par le modèle**, dans un dossier temporaire et avec un délai maximal. L'isolation dépend de la machine et figure dans le résultat (`environment.sandbox`) :

| Valeur | Réseau | Disque |
|---|---|---|
| `bwrap` (Linux, paquet bubblewrap) | coupé | lecture seule hors du dossier temporaire |
| `unshare` (Linux) | coupé | droits de votre compte |
| `static` (Windows, ou Linux sans les deux précédents) | scripts qui appellent les modules réseau courants refusés, sans blocage réel | droits de votre compte |

En mode `static`, préférez une machine virtuelle ou un compte dédié pour un modèle en qui vous n'avez pas confiance.

## Ajouter un profil

Copiez un profil existant dans `profiles/<famille>/`, adaptez-le, puis lancez `python -m bench validate <profil>`. Un champ inconnu ou manquant est refusé. Un profil où il reste des `TODO` peut figurer dans le dépôt : il est affiché « à compléter », mais ne se lance pas.

- `server_args` contient **tous** les flags, sauf `--host` et `--port`, ajoutés par le runner. Tout GGUF cité doit figurer dans `model.files`.
- `engine.env` (facultatif) contient les variables d'environnement qui changent le comportement du moteur.
- `model.files[].sha256` est facultatif. `python -m bench hash` le calcule.

### Cas d'un fork

- `engine.flavor: fork` et `engine.repo` sont obligatoires.
- Déclarez `version.commit` seul. Le numéro de build de llama.cpp compte les commits du clone : il change avec un clone partiel, et n'a pas le même sens d'un fork à l'autre.
- Compilez depuis un clone git, sinon le binaire annonce `commit unknown` et le run est rejeté.
- Un format de `--version` inconnu est toléré tant qu'il contient un commit (`commit abc1234`) ou un build (`b1234`).
- Sans champ `timings`, la vitesse est mesurée côté client et marquée comme telle.

### Avalon

Constaté dans le code de [freriadoc/Avalon](https://github.com/freriadoc/Avalon) au commit `0a9a073` :

- `--version`, `/props` et `timings` ont le même format que llama.cpp, avec `draft_n` et `draft_n_accepted` pour le MTP.
- Le cache d'experts en VRAM, principal atout d'Avalon, n'existe que dans son backend CUDA/HIP (ROCm). **Sous Vulkan, il est inactif**, et il faut `--moe-cache off` pour que `--fit` puisse placer des experts en VRAM.
- Quatre opérations de Qwen4 (`QSA_SELECT`, `QSA_DECODE`, `PLE_MIX`, `SSM_CONV_DIL`) n'ont pas de noyau Vulkan dans Avalon.

## Ajouter une épreuve

Créez `tasks/<catégorie>/<id>.yaml` avec `prompt`, `grading` (`checks`, `choice`, `number` ou `script`), `expected` et `points`. Ajoutez une bonne et une mauvaise réponse dans `tests/reference_answers.yaml` : les tests vérifient que la première obtient tous les points et la seconde non. Les expressions régulières s'écrivent en minuscules et sans accents, car la réponse est normalisée avant la notation. Toute modification change l'empreinte du jeu d'épreuves, donc les scores ne sont plus comparables aux précédents.

```bash
pip install -r requirements-dev.txt
pytest
```
