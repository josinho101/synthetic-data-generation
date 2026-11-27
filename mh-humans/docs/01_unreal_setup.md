# 1. Unreal Engine setup

[README](../README.md) · **Unreal setup** · [Garments](02_garments.md) · [Build pipeline](03_build_pipeline.md) ·
[USD export](04_usd_export.md) · [Unreal bake](05_unreal_bake.md)

The pipeline drives **Unreal Engine 5.8 with MetaHuman Creator** headless. It starts one windowless
`UnrealEditor-Cmd` process per human, which runs `ue/make_character.py` inside the editor's Python. There is no
manual step per human. The one-time setup is below.

## 1.1 Requirements

| Item | Used here | Notes |
|---|---|---|
| OS | Linux (tested on Ubuntu) | the paths below are Linux; Unreal also runs on Windows |
| Unreal Engine | **5.8** (tested 5.8.4), installed at `<UE_ROOT>` | 5.8 is required: parametric MetaHuman Creator is in the engine (the `MetaHumanCharacter` plugin) |
| CPU / RAM | tested: 8 cores, 31 GB RAM + 32 GB swap | one character peaks at about 15 GB; hence one process per human |
| GPU | tested: NVIDIA Tesla T4 (16 GB) | `-RenderOffscreen`; textures and mesh build use it |
| Epic Games account | signed in once in the editor | MetaHuman auto-rig and skin textures are **cloud services** (§1.5) |
| Disk | ~30 GB engine + project; ~450 MB raw + ~85 MB final per human | raw exports are kept in `<run>/raw/` |
| Python | `../mpfb-humans/.venv` | usd-core, numpy, pillow, scipy, pyyaml (shared with mpfb-humans) |
| Blender + MPFB | Blender 5.3 | previews only (same renderer as mpfb-humans) |

## 1.2 Install the engine

1. Install UE 5.8 (Epic launcher, or a source build for Linux) to a fixed folder, `<UE_ROOT>`.
2. Check that the headless editor exists: `<UE_ROOT>/Engine/Binaries/Linux/UnrealEditor-Cmd`.
3. Put the folder in `configs/unreal.yaml` → `engine`.

## 1.3 The Unreal project

The pipeline needs one Unreal project. It holds the generated character assets (`/Game/MHChars`) and the
imported outfits (`/Game/Outfits`). Its path, `<UE_PROJECT_DIR>/<Project>.uproject`, goes in `configs/unreal.yaml` →
`project`.

1. Create a project in UE 5.8 (any template; a blank one is enough).
2. Enable the plugins in §1.4 and restart the editor.
3. Sign in for the MetaHuman cloud services (§1.5).
4. Import the outfits ([Garments §2.1](02_garments.md#21-installing-outfits-one-time)).
5. **Close the editor.** The pipeline refuses to start while a GUI `UnrealEditor` is running, because both would
   open the same project.

`configs/unreal.yaml`:

```yaml
engine: <UE_ROOT>                                  # e.g. ~/UnrealEngine/UE_5.8
project: <UE_PROJECT_DIR>/<Project>.uproject
package: /Game/MHChars          # generated characters (+ /Build, /Geometry); overwritten per human id
timeout_s: 1800                 # per character
retries: 1                      # re-run a failed character once (cloud hiccups)
extra_args: [-unattended, -nosplash, -nopause, -RenderOffscreen, -stdout, -EnablePlugins=USDImporter]
texture_resolution: 4096        # skin texture sources from the cloud: 2048 / 4096 / 8192
```

## 1.4 Plugins

| Plugin | How it is enabled | Why |
|---|---|---|
| **MetaHumanCharacter** | in the `.uproject` (`"Enabled": true`) | MetaHuman Creator: character asset, face/body editing, wardrobe, build, export (`MetaHumanCharacterEditorSubsystem`, `MetaHumanCharacterExportBlueprintLibrary`) |
| **MetaHumanCoreTech** | in the `.uproject` | face model, texture synthesis, rig logic used by MetaHumanCharacter |
| MetaHumanSDK | engine default (on) | cloud requests (auto-rig, texture synthesis), DNA import |
| **USDImporter** | **per run**: `-EnablePlugins=USDImporter` in `extra_args` | the USD exporter for meshes (`AssetExportTask` → `.usda`); kept out of the project so the editor stays lean |
| Python Editor Script Plugin | active in this setup (the editor log shows `LogPython`) | runs `-ExecutePythonScript=ue/make_character.py`; if the script silently does nothing, enable it under *Edit → Plugins* |
| Editor Scripting Utilities | pulled in by MetaHumanCharacter | `EditorAssetLibrary` (create, delete, save assets) |
| HairStrands | pulled in by MetaHumanSDK | grooms and their card meshes |

The relevant part of the `.uproject`:

```json
"Plugins": [
  {"Name": "MetaHumanCharacter", "Enabled": true},
  {"Name": "MetaHumanCoreTech", "Enabled": true}
]
```

## 1.5 Epic sign-in (cloud services)

Two build steps are Epic **cloud** requests:

- **Auto-rig:** `request_auto_rigging`, rig type `JOINTS_ONLY`.
- **Skin texture sources:** `request_texture_sources`, at 4K.

They need the editor to be signed in to an Epic account with MetaHuman access:

1. Open the project in the editor, create or open a MetaHuman character, and run *Auto-Rig* once. The editor
   asks you to sign in.
2. The sign-in is stored with the user's editor settings and **persists**: later headless runs reuse it. If a
   run fails at `auto_rig` or `texture_sources`, sign in again in the editor and re-run with `--resume`.

The `LogEOSSDK ... GetBlockList` warnings in `ue_make.log` are harmless (Epic's friends service).

## 1.6 Python environment

The pipeline runs with mpfb-humans' virtual environment, because it reuses mpfb's sampler, validator and preview
renderer:

```bash
cd synthetic-data-generation/mh-humans
../mpfb-humans/.venv/bin/python -m pytest -q tests      # 16 tests, no Unreal needed
```

Unreal's own embedded Python runs `ue/*.py`. These scripts only `import unreal` plus the standard library.

## 1.7 Previews (Blender)

Each human gets an `<id>.png` with front and side views, and each run a `contact_sheet.png`. They are rendered by
`scripts/blender_preview.py`, which uses mpfb-humans' preview code (`configs/export.yaml` → `preview`). Blender must
be on `PATH`, with the MPFB extension installed for that Blender version. After a Blender upgrade, install MPFB
again or copy the old config folder to the new version (`~/.config/blender/<old>` → `<new>`) so MPFB loads. A failed preview is only a
warning. Run `scripts/make_previews.py <run> [--force]` to fill in previews for an existing run.

## 1.8 Checks

| Symptom | Cause / fix |
|---|---|
| `an Unreal editor is running: close it` | close the GUI editor; the pipeline checks with `pgrep -x UnrealEditor` |
| fails at `auto_rig` / `texture_sources` | cloud / sign-in problem (§1.5); `retries: 1` re-runs once automatically |
| `no report (rc timeout)` | over `timeout_s`; see `<run>/raw/<id>/ue_make.log` |
| `wardrobe item not found` | the outfit or groom path in the config does not exist in the project or engine ([Garments](02_garments.md)) |
| RAM / swap exhausted | one human per process is deliberate (the MetaHuman assembly leaks memory on Linux); do not run two pipelines at once |

## 1.9 The bake sessions (GUI binary, offscreen)

The Unreal bake ([docs/05](05_unreal_bake.md)) needs the engine loop to keep ticking while a Python script steps
the animation. It therefore runs the GUI binary `Engine/Binaries/Linux/UnrealEditor` with
`-ExecCmds="py <script>" -RenderOffscreen` (no window), not `UnrealEditor-Cmd -ExecutePythonScript`.

- **Plugin:** `GeometryScripting` is needed in addition to `USDImporter`. `run_ue_script` adds it on the command
  line, so the project does not need it enabled.
- **Engine content:** the clips come from the engine's MetaHuman content (`/MetaHumanCharacter/Optional/Animation`).
- **Editor closed:** same rule as for the make. The editor must be closed while the pipeline runs.
