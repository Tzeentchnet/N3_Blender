# N3 Asset Tools for Blender

> [!IMPORTANT]
> **Looking for N3 Recomp?**
> Go directly to
> **[Tzeentchnet/N3-Ninety-Nine-Nights-Recomp](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp)**
> for the game recompilation project and its mod tooling.

N3 Asset Tools is a read-only Blender 5.2 extension for researching and
importing assets from *N3: Ninety-Nine Nights*. It works with files extracted
from a copy of the game supplied by the user; no retail assets are included.

> [!WARNING]
> This is a research preview, not a general-purpose editor. Import is
> available, but export and native N3 writing are not.

## Features

<img align="right" width="340" src="docs/images/n3-inphyy-render.png" alt="Inphyy mid-swing with her sword, winged armor, and ponytail, rendered in Blender">

- **Rigged characters** - Import paired character packages as skinned meshes,
  materials, armatures, bone weights, and bind poses.
- **Source animations** - Create representative, selected-index/range, or all
  source clips as Blender Actions while preserving their original order.
- **Level previews** - Build scenes from terrain, layered texture previews,
  static prop placement, navigation geometry, and camera-state samples.
- **Static asset libraries** - Resolve packaged `.skin`, `.bm`, and `.36t`
  dependencies in memory without extracting package members.
- **Loose models and descriptors** - Import standalone `.bm` models and
  `.skin` descriptors with supported materials and textures.
- **Texture decoding** - Preview R8, RG8, RGBA8, DXT1, DXT3, and DXT5
  Xbox 360 textures directly in Blender.
- **Research metadata** - Retain source hashes, format profiles, unresolved
  dependencies, opaque ranges, and evidence labels as Blender metadata.
- **Attachment diagnostics** - Inspect an explicitly selected weapon,
  accessory, or secondary model as a detached preview without inventing a
  bone or socket relationship.

Package members are read in memory. Imported texture previews are packed into
the `.blend` so supported scenes can be saved and reopened without silently
losing generated image data.

## Current read-only research status

Character meshes, armatures, weights, materials, and every supported source
clip can be imported. Terrain, static props, navigation meshes, camera
samples, and several diagnostic map grids are also available. The active
research areas are animation timing/interpolation, animation-signal linkage,
and evidence-backed character attachments.

The following remain intentionally unimplemented or unverified:

- semantic clip names, source frame rate, event markers, and signal meanings;
- automatic weapon or accessory parenting and attachment-local transforms;
- complete map reconstruction, collision, gameplay semantics, and package
  extraction;
- native asset writing or export.

See [development and research status](docs/DEVELOPMENT.md) for the detailed
state of the project, [format notes](docs/FORMATS.md) for recovered structures,
and the [roadmap](docs/ROADMAP.md) for current priorities and acceptance gates.

## Install and release policy

Version `0.14.2` is an ungated candidate, not a stable release: imports work,
but visual and runtime accuracy against the game are still being verified.
Builds are published as GitHub prereleases.

### Install in Blender

Requires Blender 5.2 or newer. The add-on is tested with Blender 5.2.2 on
Windows; it is pure Python, but other platforms are untested.

1. Download `n3_asset_tools-<version>.zip` from
   [Releases](https://github.com/Tzeentchnet/N3_Blender/releases). Do not
   unzip it.
2. In Blender, open **Edit > Preferences > Extensions**.
3. Open the Extensions menu, choose **Install from Disk**, and select the ZIP.
4. Enable **N3 Asset Tools** if Blender does not enable it automatically.
5. Open **File > Import** to access the N3 importers.

### Build a local ZIP

Building requires Windows, exactly Blender 5.2.2, and Python 3.11 or newer
available as `python`.

```powershell
git clone https://github.com/Tzeentchnet/N3_Blender.git
Set-Location .\N3_Blender
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender.exe>' `
  -BuildArchive
```

The command checks the manifest, builds
`dist\n3_asset_tools-<version>.zip`, and verifies the archive against the
source. It deliberately refuses to overwrite an existing versioned ZIP. See
the [ZIP build guide](docs/RELEASE.md) for details.

## Using the importers

Choose an importer from **File > Import**, then select the matching loose file
or package. Package-based importers resolve their required sibling packages
without writing extracted members to disk.

Keep the original file names, because paired packages are found by suffix:

| To import | Select | Must sit beside it |
| --- | --- | --- |
| Character | `*_char_res.pak` | `*_char_tex.pak` |
| Level, terrain, or static props | `*_res.pak` | matching `*_tex.pak` |
| Navigation or cameras | the level's `*_res.pak` | nothing |

The character importer defaults to three representative Actions. Choose
**Selected Indices** and enter zero-based indices or inclusive ranges such as
`0,2-5`, choose **All Source Clips**, or disable Action creation. Imported
selected and all-source-clip Actions use stable names such as
`<candidate> Clip_000`. Representative Actions include metric-selected
candidate-role labels. Neither naming mode provides recovered game names.
Representative mode needs at least three clips and a match for each role.
Otherwise it warns and imports the first three source clips instead.

The detached attachment importer is a diagnostic workflow. It requires an
explicit resource/texture pair and occurrence selection, creates an unparented
preview, and does not infer a socket from names. The selection JSON it asks for
comes from the `occurrence_inventory` section printed by
`tools/attachment_binding_report.py`, which is in the source repository but
not in the ZIP.

### Import previews

These images were rendered in Blender 5.2.2 from files imported from a
user-supplied extraction. The meshes, textures, rigs, and poses come from the
importers. The lighting, cameras, backdrops, and the arrangement of the
characters and props were added for the pictures, and the bones and navigation
edges are drawn as solid shapes so they show up in a render. The render of
Inphyy beside the feature list uses an imported body, pose, hair, skirt, and
sword, but the add-on does not join those parts for you: they were attached to
her rig by hand, the skirt was draped with Blender's cloth simulation, and the
metal was made shinier. The images show the current research preview, not
engine-verified presentation: clip 004 is a source index, not a recovered name,
and its playback speed is a guess. The game content shown belongs to its rights
holders and is not covered by this project's license.

| Character packages | Character Action (clip 004) |
| :---: | :---: |
| ![Three characters imported from separate packages](docs/images/n3-character-import.png) | ![Imported knight playing a looping run Action](docs/images/n3-character-animation.gif) |
| **Skinned mesh and armature** | **Static resource package** |
| ![Imported knight beside the same pose with its bones drawn on top](docs/images/n3-character-rig.png) | ![Windmill, houses, tent, and trees from one static resource package](docs/images/n3-prop-import.png) |
| **Level package** | **Level with navigation mesh** |
| ![Imported castle level with terrain and placed props](docs/images/n3-level-import.png) | ![Imported snow valley level with its navigation mesh in orange](docs/images/n3-navigation-import.png) |

## Historical read-only baseline

The 0.14.1 baseline exposes nine read-only import operators:

| Read-only import | Operator |
| --- | --- |
| Loose model `.bm` | `import_scene.n3_bm` |
| Loose model descriptor `.skin` | `import_scene.n3_skin` |
| Rigged character package | `import_scene.n3_character_package` |
| Static resource package | `import_scene.n3_static_resource_package` |
| Terrain package | `import_scene.n3_bsmap_terrain_package` |
| Level package | `import_scene.n3_level_package` |
| Navigation package | `import_scene.n3_navigation_package` |
| Camera package | `import_scene.n3_camera_package` |
| Detached attachment diagnostic | `import_scene.n3_detached_attachment` |

## Export boundary

No export operator is registered, and no native N3 writer is implemented.
A future exporter would write replacement files into an
[N3 Recomp](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp) mod
folder after passing that project's writer checks, and could add a small JSON
record of what was exported (a "receipt"). The current recomp stager
deliberately does not consume the optional receipt.

## Documentation

- [Development and research status](docs/DEVELOPMENT.md)
- [Format notes and evidence](docs/FORMATS.md)
- [Project roadmap](docs/ROADMAP.md)
- [Runtime animation evidence](docs/RUNTIME-ANIMATION.md)
- [Root-motion evidence](docs/ROOT-MOTION.md)
- [Attachment evidence](docs/ATTACHMENT-EVIDENCE.md)
- [ZIP build guide](docs/RELEASE.md)

## Reporting problems and contributing

Report problems in
[Issues](https://github.com/Tzeentchnet/N3_Blender/issues). Include the Blender
version, add-on version, importer, file name, and console output. Do not
attach game files. For pull requests, see the
[developer quick start](docs/DEVELOPMENT.md#developer-quick-start); tests must
use synthetic data only.

## Asset policy and license

Do not commit or distribute extracted game files, modified retail assets, disc
images, executable translations, or caches. Imported `.blend` files may
contain packed decoded textures and must remain local unless every embedded
asset is independently redistributable. Imported data records package names and
paths relative to the nearest `data` folder, not full local paths. Files saved
with version 0.14.1 or earlier can contain full local paths in their custom
properties.

The add-on source is licensed under [GPL-3.0-or-later](LICENSE).

This is an unofficial fan project. It is not affiliated with or endorsed by
the developers, publishers, or rights holders of *N3: Ninety-Nine Nights*.

<!-- n3-blender-baseline
{
  "marker_version": 1,
  "addon_version": "0.14.1",
  "blender_minimum": "5.2.0",
  "read_only": true,
  "import_operator_count": 9,
  "import_operators": [
    "import_scene.n3_bm",
    "import_scene.n3_skin",
    "import_scene.n3_character_package",
    "import_scene.n3_static_resource_package",
    "import_scene.n3_bsmap_terrain_package",
    "import_scene.n3_level_package",
    "import_scene.n3_navigation_package",
    "import_scene.n3_camera_package",
    "import_scene.n3_detached_attachment"
  ],
  "package_members": "in-memory",
  "redistributable_fixtures": "synthetic",
  "exporter": false,
  "native_writer": false,
  "recomp_receipt_consumer": false,
  "receipt_schema_version": 1,
  "receipt_schema_sha256": "90875ac34aaca8d7a81524b6215582900b7da7d707951738de808e98fdb5855b",
  "visual_gates_passed": false,
  "runtime_gates_passed": false
}
-->
