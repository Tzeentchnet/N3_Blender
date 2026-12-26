# Development and research status

This document contains the technical project status and contributor guidance
that would otherwise overwhelm the user-facing README. N3 Asset Tools remains
an evidence-driven, read-only Blender extension. Observed structures are kept
separate from inferred preview behavior, and no writer is exposed.

Terms used throughout these documents:

- **Recomp**: the separate
  [N3 Recomp](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp)
  project. Its **stager** assembles mods for that project.
- **Owned** or **private corpus**: files extracted from the maintainer's own
  copy of the game. They are never distributed.
- **Gate**: a check that must pass before a capability is called supported.

## Current development focus

The active work is:

1. source animation timing and interpolation;
2. animation-signal payload and clip linkage;
3. weapon, accessory, and secondary-model attachments backed by package,
   format, or runtime evidence;
4. multi-character deformation validation.

All supported source clips can be imported through none, representative,
selected-index/range, or all-clip modes. Selected and all-clip Actions use
neutral `Clip_###` labels; representative Actions currently include
metric-selected candidate-role labels. Semantic names remain unproven. Signal
vocabulary does not create timeline markers without concrete records linked to
package members and clip indices.

Map import remains supported and regression-tested at the 0.13.0 baseline.
New map-format expansion is deferred unless it fixes a regression, unblocks
animation or attachment work, or has new evidence. The
[project roadmap](ROADMAP.md) is the single source for milestone order,
prioritized implementation tasks, and acceptance gates.

## Foundation prerelease

The manifest identifies `0.14.2` as an ungated prerelease, not a stable
release. A source-matching archive may be published as a GitHub prerelease
without closing the remaining visual, runtime, corpus, or writer gates.
Current source registers nine import operators and zero exports. No native
writer exists, and the recomp does not consume the optional Blender receipt.

The selected private character baseline covers 36 package pairs, 3,121
candidates, and 67 unique animation payloads. It is aggregate evidence, not a
complete release corpus. Blender 5.2.2 synthetic source/save-reopen testing
has passed, while the private deformation comparison remains
`preview-regression-only`. Neither result approves a stable release or
engine-accurate presentation. The recorded evidence and remaining gates are
summarized in the [roadmap](ROADMAP.md).

The `0.14.2` source was also run on one retail disc (USA, Europe) in Blender
5.2.2, calling the import operators on every matching file. All 36 level
packages imported, along with their terrain, navigation, and cameras, as did
all 164 static packages, all 187 loose `.bm` files, and 35 of 36 character
packages. `pfved_char_res.pak` is refused because it holds no supported skinned
model. Of 216 loose `.skin` files, 173 imported and 43 were refused because a
model they name is not on the disc. This shows that the files import cleanly,
not that they look or move as they do in the game.

## Read-only implementation status

### Loose models, descriptors, and textures

- All 187 observed loose `.bm` files and their 231 mesh records pass the
  bounded reader, including triangle lists, triangle strips, compact records,
  and zero-mesh placeholders.
- Supported geometry retains positions, normals, UVs, material colors,
  texture references, transforms, source identity, and bounded unknown ranges.
- All 216 observed loose `.skin` descriptors parse without assigning
  unsupported skeletal or shader semantics.
- `.36t` preview decoding supports R8, RG8, RGBA8, DXT1, DXT3, and DXT5,
  including observed Xbox 360 tiled addressing, endian conversion, and
  swizzles.
- Generated texture previews are packed into the `.blend` and covered by
  save/reopen pixel checks.

The `(x, -z, y)` conversion, default `0.01` scale, UV handling, and several
shading choices remain evidence-labeled preview behavior rather than writer
invariants.

### Characters and animation

- The bounded package profile validates 521 observed packages and all 63,127
  entries while retaining duplicate case-normalized names as ambiguous.
- Paired character resource and texture packages resolve complete model,
  descriptor, animation, and required-texture dependency sets in memory.
- Marker-2 models decode bone palettes plus one-, two-, and four-influence
  skinning with validated weights and palette indices.
- Character animation parsing recovers inverse-bind matrices, hierarchy
  fields, default local transforms, clip bounds, and translation, quaternion,
  and scale tracks.
- One selected 75-bone validation target imports seven meshes, 12,527 fully
  weighted vertices, seven required textures, and all 162 source clips as
  ordered Blender Actions that survive save/reopen.
- Original clip names, source frame rate, interpolation mode 2, loop behavior,
  root-motion consumption, and event meanings remain unproven.
- Bounded animation-signal readers retain source records and opaque fields but
  do not yet prove `.ba` clip linkage; the importer creates no timeline
  markers.

The detailed binary profiles and evidence limits are in
[format notes](FORMATS.md). Runtime observations are separated into
[runtime animation](RUNTIME-ANIMATION.md) and
[root-motion](ROOT-MOTION.md) records.

### Attachments

No weapon or accessory is automatically assigned to a bone. Bone names alone
are not socket evidence. The detached attachment preview requires explicit
archive occurrences and descriptor identity, reparses both package inputs,
and creates an unparented collection instance with hypothesis metadata.
Socket identity and attachment-local transforms remain unknown. See
[attachment evidence](ATTACHMENT-EVIDENCE.md) for the current experiments and
blocked gates.

### Levels and environment assets

- Static resource packages resolve `.skin -> .bm -> .36t` dependencies without
  extracting package members.
- Terrain packages import the proven `.BSMAP` height grid, layered texture
  preview, and bounded auxiliary-grid diagnostics.
- Navigation packages import triangle geometry, adjacency, face flags, and
  trailing records without assigning gameplay meanings.
- Camera packages import bounded static eye, target, and FOV samples without
  inventing timing or category semantics.
- Level packages combine terrain, navigation, and static prop placement using
  shared Blender collections for reusable geometry.
- Unsupported static assets remain visible as issue-bearing markers instead
  of being silently dropped.

Complete level reconstruction, collision, navigation-flag meaning,
prop-attribute runtime semantics, parent/event behavior, exact terrain
blending, and remaining map sections are not implemented.

## Export boundary

No export operator is registered, and no native N3 writer is implemented. A
writer must remain unavailable until a named profile passes byte-identical
unmodified round trips across its complete private corpus, modified-output
reparse, mod validation, staging, and isolated in-game validation.

A future constrained exporter may write author-owned replacements only under
`mods/<id>/files/data/` and may place `n3-blender-export.json` beside
`mod.toml`. The envelope belongs to the recomp's version-1 schema. The current
recomp stager deliberately does not consume the optional receipt. The add-on
must never write to an owned extraction or `out/game/`.

## Developer quick start

Run the pure-Python codec and repository tests:

```powershell
python -B -m unittest discover -s tests
python -B tools\check_manifest.py
python -B tools\check_consistency.py
```

Run the Blender source and save/reopen smoke test with an isolated Blender
profile:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender.exe>'
```

The smoke tests cover save/reopen, rollback of failed imports, and local-path
leaks. The wrapper currently requires exactly Blender 5.2.2. The
[ZIP build guide](RELEASE.md) covers building and verifying a local archive.
To test the installed extension in an isolated profile, build the ZIP and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender.exe>' `
  -ArchivePath '.\dist\n3_asset_tools-<version>.zip'
```

Inspect a local loose asset without Blender:

```powershell
python tools\inspect_asset.py 'path\to\asset.bm'
python tools\inspect_asset.py 'path\to\descriptor.skin'
python tools\inspect_asset.py 'path\to\texture.36t'
python tools\inspect_asset.py 'path\to\companion.ba'
python tools\inspect_asset.py 'path\to\map.bsmap'
python tools\inspect_asset.py 'path\to\map.nav'
python tools\inspect_asset.py 'path\to\camera.cam'
python tools\inspect_asset.py 'path\to\PROPATTR.bsattr'
python tools\inspect_asset.py 'path\to\level_res.pak'
```

Binary format logic should remain independent from Blender UI code so it can
be covered by headless synthetic tests.

## Content policy

Do not commit or distribute extracted game files, modified retail assets, disc
images, executable translations, caches, or saved `.blend` files containing
retail-derived textures. Local extracted files are private research fixtures.
Only synthetic redistributable bytes belong in unit tests. Private-corpus
checks may record hashes and aggregate structural metadata, never retail
payloads.
