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

Version `0.14.1` is an ungated candidate published as a prerelease, not a
stable release. A verified candidate ZIP may be published as a GitHub
prerelease while visual and runtime acceptance gates remain open; publication
does not approve engine-accurate presentation. To try the current source,
build an extension archive with Blender 5.2.2.

### Requirements

- Blender 5.2.2
- Windows PowerShell
- Python available as `python`
- A local clone of this repository

### Build a local ZIP

```powershell
git clone https://github.com/Tzeentchnet/N3_Blender.git
Set-Location .\N3_Blender
& .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender.exe>' `
  -BuildArchive
```

The command checks the manifest, builds `dist\n3_asset_tools-0.14.1.zip`, and
verifies the archive against the source. The wrapper deliberately refuses to
overwrite an existing versioned ZIP.

For build requirements and details, see the
[ZIP build guide](docs/RELEASE.md).

### Install in Blender

1. Open **Edit > Preferences > Extensions**.
2. Open the Extensions menu and choose **Install from Disk**.
3. Select the locally built `n3_asset_tools-0.14.1.zip`.
4. Enable **N3 Asset Tools** if Blender does not enable it automatically.
5. Open **File > Import** to access the N3 importers.

## Using the importers

Choose an importer from **File > Import**, then select the matching loose file
or package. Package-based importers resolve their required sibling packages
without writing extracted members to disk.

The character importer defaults to three representative Actions. Choose
**Selected Indices** and enter zero-based indices or inclusive ranges such as
`0,2-5`, choose **All Source Clips**, or disable Action creation. Imported
selected and all-source-clip Actions use stable names such as
`<candidate> Clip_000`. Representative Actions include metric-selected
candidate-role labels. Neither naming mode provides recovered game names.

The detached attachment importer is a diagnostic workflow. It requires an
explicit resource/texture pair and occurrence selection, creates an unparented
preview, and does not infer a socket from names.

### Import previews

These captures were produced through Blender 5.2.2's installed-extension
**File > Import** workflow using a user-supplied extraction. They show the
current research preview, not engine-verified presentation. `Clip_013` is a
neutral source index, not a recovered animation name.

| Character package | Character Action (`Clip_013`) |
| :---: | :---: |
| ![Retail N3 character package import preview](docs/images/n3-character-import.png) | ![Retail N3 character Action preview](docs/images/n3-character-animation.gif) |
| **Static resource package** | **Level package** |
| ![Retail N3 static resource package import preview](docs/images/n3-prop-import.png) | ![Retail N3 level package import preview](docs/images/n3-level-import.png) |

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
Future replacement payloads must remain under the recomp's author-owned mod
paths and pass its documented writer gates. The current recomp stager
deliberately does not consume that optional receipt.

## Documentation

- [Development and research status](docs/DEVELOPMENT.md)
- [Format notes and evidence](docs/FORMATS.md)
- [Project roadmap](docs/ROADMAP.md)
- [Runtime animation evidence](docs/RUNTIME-ANIMATION.md)
- [Root-motion evidence](docs/ROOT-MOTION.md)
- [Attachment evidence](docs/ATTACHMENT-EVIDENCE.md)
- [ZIP build guide](docs/RELEASE.md)

## Asset policy and license

Do not commit or distribute extracted game files, modified retail assets, disc
images, executable translations, or caches. Imported `.blend` files may
contain packed decoded textures and must remain local unless every embedded
asset is independently redistributable.

The add-on source is licensed under [GPL-3.0-or-later](LICENSE).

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
