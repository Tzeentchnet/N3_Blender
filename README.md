# N3 Asset Tools for Blender

N3 Asset Tools is a Blender 5.2 Extension for researching and importing assets
from *N3: Ninety-Nine Nights*. It operates on files extracted from a copy of
the game supplied by the user; no retail assets are included.

## Current development focus

The active work is now source timing/interpolation and animation-signal
research plus evidence-backed **attachments**: weapons, accessories, or
secondary models bound to character bones or sockets. Every supported source
clip can now be imported as an Action, but the current implementation does not
claim original clip names, event markers, a socket map, or name-only
attachment parenting.

Map import remains supported and regression-tested at the 0.13.0 baseline.
Potential map work is preserved as a deferred backlog rather than mixed into
the animation milestone. See [the project roadmap](docs/ROADMAP.md) for the
animation, attachment, validation, and future map gates, and
[the repository work queue](https://github.com/Tzeentchnet/N3_Blender/blob/main/TODO.md)
for the prioritized implementation checklist.

The shipped evidence records explain the limits and next experiments for
[runtime animation](docs/RUNTIME-ANIMATION.md),
[root motion](docs/ROOT-MOTION.md), and
[attachment binding](docs/ATTACHMENT-EVIDENCE.md).
[Signal and clip evidence](docs/FORMATS.md#animation-types-signals-and-notify-status)
is summarized in the format notes; the roadmap has the completed/partial/blocked
matrix. A bounded resolver observation identifies one animation resource, not
its actor or gameplay semantics. None of these records enables a writer.

## Foundation candidate

The manifest identifies `0.14.1` as an ungated candidate, not a completed
release. Static checks find nine import operators and zero exports; no native
writer exists and the recomp receipt consumer is `false`. The manifest lists
44 explicit shipped paths; Blender implicitly adds the manifest for 45 archive
files. Blender 5.2.2 synthetic source/save-reopen smoke passed. The private
six-pair/54-sample deformation comparison remains `preview-regression-only`,
with metre and release approval false; neither result approves the candidate
for release. No `0.14.1` Blender-built release ZIP or isolated-installed
release has been claimed.

The source checkout contains the version-1 aggregate character snapshot
`docs\snapshots\character-animation-0.14.0.json` (SHA-256
`dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`).
Two private `--check` runs matched it byte-for-byte; they cover 36 character
package pairs, 3,121 candidates, and 67 unique animation payloads, not the
complete release corpus. The reproducible commands, counts, padding, pin,
and limitations are in [the release procedure](docs/RELEASE.md) and
[format notes](docs/FORMATS.md). The report tools and snapshot are in the
source checkout, not the extension ZIP.

The original snapshot comparison used recomp HEAD
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16` and an earlier closeout used
`74897d56dfc9ed853a752a4ffd853040d63526a4`. This integration lane began from
clean base revisions add-on `fd27105854501f2edd701c71f01a9578b78a53bd` and
recomp `bc062b2b7b148ae5f53cf14bfc69464f1ada2d37`; the current changes were
validated on top of them and are not included in those hashes. They are not
release pins. The latest local lane passed 456 synthetic tests per Python
interpreter. The verified in-memory CI archive fingerprint and its scope are
recorded in [the release procedure](docs/RELEASE.md). Hosted
[run 41683738344](https://github.com/Tzeentchnet/N3_Blender/actions/runs/41683738344)
passed 316 tests on each of Ubuntu and Windows at the add-on base commit,
with zero artifacts; it does not cover subsequent changes, Blender, or the
private corpus. ZIPs remain local-only.

## Historical read-only baseline

The 0.14.1 baseline marker below describes the current source operator
contract, not a completed release; the 0.14.0 Blender results remain
historical. Its receipt-schema fingerprint is the SHA-256 of UTF-8 JSON with
sorted keys, compact separators, and unescaped non-ASCII characters; the
receipt remains an unconsumed future contract. The historical `0.14.0`
release had eight imports; the ninth is the detached diagnostic described below.
Run `python -B tools\check_consistency.py` for local checks; use
`python -B tools\check_consistency.py --recomp-root '<recomp-checkout>'`
to check marker parity and the receipt schema against the local recomp.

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

## Current read-only research status

- Loose `.bm` model files:
  - all 187 files and 231 mesh records in the complete observed loose corpus
    parse, including zero-mesh placeholders and compact Fx/Sky/root variants;
  - triangle-list and triangle-strip topology;
  - positions, normals, UVs, material colors, texture references, and per-mesh
    transforms;
  - position-stream trailers, record gaps, and compact records without
    transforms are retained and surfaced explicitly;
  - source SHA-256, read-profile version, byte order, and bounded unresolved
    ranges are retained as namespaced Blender custom properties;
  - `(x, -z, y)` axis conversion and a default scale of `0.01` are current
    research hypotheses, not in-game-verified writer invariants.
- Loose and package-member `.36t` texture files:
  - strict zlib payload decompression and the exact packed raw-payload
    profile where stored and decompressed sizes match;
  - Xenos 2D and 3D tiled texture addressing and endian conversion;
  - R8, RG8, RGBA8, DXT1, DXT3, and DXT5 decoding;
  - texture swizzle application;
  - mip-zero preview decodes all 1,047 observed loose textures: 1,010 2D
    images, slice zero of 36 volume textures, and face zero of one cube
    texture. Full volume/cube import, mip, array, and color-space semantics are
    not claimed;
  - decoded previews are encoded as in-memory PNG data and packed into the
    `.blend`. A Blender save/reopen regression compares persisted pixels so
    generated image buffers cannot silently reopen as black.
- Case-insensitive sibling `.36t` discovery for texture names referenced by a
  `.bm` material. Ambiguous case-insensitive matches are reported rather than
  selected silently.
- Loose `.skin` dependency/material descriptors:
  - all 216 observed files parse without assigning skeletal meaning;
  - one model reference, effect and texture references, 632 observed typed
    parameter records, source identity, and opaque ranges are retained;
  - all 259 primary material-pass records parse with their effect, texture,
    parameter, and opaque-tail boundaries;
  - 14 recognized parameters plus two effect and five texture references
    outside explicit pass arrays are surfaced as pass-tail metadata by byte
    containment without assigning secondary-pass or shader semantics;
  - **File > Import > N3 Model Descriptor (.skin)** resolves the referenced
    loose `.bm`, imports it, and stores descriptor metadata on the collection
    and objects;
  - for all 173 currently resolvable descriptors, the pass count equals the
    referenced model-record count. Ordered pass metadata is attached to the
    corresponding object and material without changing shader values;
  - unresolved or ambiguous model, effect, and texture dependencies remain
    visible. In the current local corpus, 173 of 216 model references resolve
    uniquely.
- Package-backed rigged characters:
  - one bounded container profile validates 521 packages and all 63,127
    entries; duplicate case-normalized names remain ambiguous and the distinct
    `portrait_cache.pak` profile is rejected;
  - paired `*_char_res.pak` / `*_char_tex.pak` inventory selects only complete
    model, descriptor, animation, and required-texture dependency sets;
  - marker-2 `.bm` records decode counted bone palettes plus one-, two-, and
    four-influence skinning, with normalized weights and in-range palettes;
  - strict character `.ba` parsing recovers inverse-bind matrices, default
    local transforms, explicit parent-name fields cross-checked against bind
    composition, per-clip frame bounds, and translation/quaternion/scale
    tracks;
  - **File > Import > N3 Character Package (.pak)** imports the deterministic
    first recoverable candidate or an exact candidate name;
  - the selected owned-corpus target, `C_LP_KF1`, imports seven meshes with
    12,527 fully weighted vertices, 75 bones, seven required textures, and 162
    source clips;
  - Principled materials use only suffix/name evidence for base color,
    non-color normal maps, and supported non-color specular maps. Cubemap and
    unproven effect behavior remain metadata;
  - the Animations option supports no Actions, three metric-selected
    representative candidates, a validated zero-based index/range selection,
    or every source clip. Direct clips use neutral names such as `Clip_000`;
    original names, frame rate, and event meanings remain unproven;
  - each Action retains the source clip index, frame and key counts, package
    member, source hash, format/hierarchy profiles, import mode, and explicit
    timing/notify limitations. Repeated source-frame keys are retained in
    order;
  - source row-vector quaternion rotations are transposed into their recovered
    local-matrix convention. Each source pose is then rebased from the N3 bind
    basis into Blender's actual edit-bone rest basis before its hierarchical
    local pose basis is derived;
  - all 162 clips of the selected 75-bone private validation target import in
    source order, save, and reopen as 162 Actions. The measured Blender 5.2.2
    background run created 121,500 layered F-curves and 5,120,703 keyframes in
    35.658 seconds; the 48,509,105-byte scene reopened in 0.581 seconds;
  - the game-data authoring tables define 27 animation types and 42 animation
    signal kinds, including hit, sound, particle, weapon visibility, and trail
    events. Pure-Python AS-101 and INFO-100 readers retain bounded records,
    source offsets, hashes, and opaque fields; they do not prove payload
    meanings or link records to `.ba` clips. The importer deliberately creates
    no timeline markers;
  - the next animation milestone establishes timing, mode-2 interpolation,
    loop/root-motion conventions, and the storage/linkage of animation
    signals without inventing semantic clip names.
- Character attachments:
  - no weapon/accessory-to-bone relationship is currently assigned;
  - bone names alone are not treated as socket evidence;
  - **File > Import > N3 Detached Attachment Preview (.pak)** requires an
    explicit resource/texture pair, their logical archive paths and occurrence
    numbers, and a selection JSON object containing `resource_archive`,
    `texture_archive`, and `descriptor` records copied from the occurrence
    inventory. In the source-only `tools\attachment_binding_report.py` output,
    copy the two archive records and one descriptor from the same
    `occurrence_inventory.pairs` member list into that object. The descriptor
    record supplies its package-member index, path hash, size, and content
    hash; identical or case-colliding members are not selected by name or hash.
    Archive paths are relative to the inventory root; the paths and archive
    occurrence numbers are caller-supplied labels, not fields inside a PAK;
  - preflight reparses both packages and resolves each model and texture
    reference by its own occurrence. Missing or ambiguous textures permit only
    an explicitly requested, entirely untextured diagnostic. Unsafe,
    unsupported, or ambiguous models and unverified pass-count mismatches
    produce no preview geometry;
  - each preview is an unparented collection instance with a separate asset
    collection and persistent identity, dependency, and hypothesis metadata.
    Socket and attachment-local transform remain explicitly unknown; animation
    changes do not bind or move the detached asset.
- Package-backed static resource libraries:
  - **File > Import > N3 Static Resource Package (.pak)** pairs any selected
    `*_res.pak` with its case-insensitive `*_tex.pak` sibling and resolves
    `.skin -> .bm -> .36t` dependencies without extracting package members;
  - only marker-1 static models are imported. Marker-2 rigged models,
    malformed members, ambiguous names, missing dependencies, and material
    pass-count mismatches remain explicit issues rather than silent fallbacks;
  - each descriptor/model pair is placed in its own Blender subcollection with
    package/member identity, hashes, format profiles, unresolved dependencies,
    and material-assignment evidence retained as custom properties;
  - across all 36 observed `*_res1_res.pak` level-resource pairs, 3,737 valid
    descriptor/model candidates parse as marker-1 static models containing
    7,849 mesh records and 13,773,449 vertices. Forty-seven other `.skin`
    members retain explicit parse failures, 12 valid candidates retain missing
    required texture references, 43 retain unequal pass counts, and 547
    unpaired `.bm` members remain inventory rather than silently imported;
  - the smallest observed level-resource pair, `vz_my0_res1`, resolves all 16
    descriptor/model pairs as 36 mesh records and 16 referenced textures. One
    seven-record model has only four descriptor passes, so all geometry is
    retained with embedded-material previews while the unproven pass mapping is
    recorded as a warning;
  - the static-library operator does not apply `.BSMAP` placement.
    `SKINLIST.DAT`, `.BSATTR`, `.NAV`, camera, and unpaired `.BM` members
    remain unused or unplaced inventory in that independent workflow.
- Package-backed terrain heightfields:
  - **File > Import > N3 Terrain Package (.pak)** imports the proven section-1
    `.BSMAP` height grid as a Blender quad surface without extracting package
    members;
  - all 36 observed maps use the same big-endian `FCM` version-101 profile
    with 20 bounded sections. Their height grids total 5,798,636 vertices and
    5,771,200 cells;
  - cell spacing is 200 source units. Across 30 maps, 1,666,067 embedded
    section-17 positions match bilinear samples from the height grid with
    about 1.02 source units mean absolute error and 4.15 units at the 95th
    percentile;
  - seven observed `0xFFFF` height samples are treated as missing values and
    cells touching them are omitted instead of producing vertical spikes;
  - sections 2 and 3 are strict terrain-vertex-sized `u32` grids, while
    sections 6 and 19 are strict double-cell-resolution `u8` grids. All four
    are retained as packed diagnostic images with exact payload hashes;
  - section 2 contains 130 observed packed values. Its low 24 bits form
    grayscale and tinted RGB palettes, so Blender exposes them as a point
    color attribute and an opt-in material multiplier. Runtime color or
    lighting semantics remain explicitly unverified;
  - section 6 contains only flag-like values `0, 1, 2, 4, 8, 16`.
    `96.058176%` of all navigation face centroids sample value `0`, compared
    with `18.135106%` of the complete grid. This is recorded as a strong
    navigation association, not promoted to collision or walkability;
  - every map references five 512-square DXT3 detail layers followed by one
    map-named 512-square RGBA8 control texture. All 216 references resolve
    uniquely in the paired texture packages;
  - section 16 is a 512-square material-ID raster. Its IDs map exactly to the
    first five texture names across all maps. After a vertical correction,
    base/maximum RGBA control dominance predicts those IDs for 8,994,043 of
    9,437,184 pixels (95.304309%), proving layer order and orientation;
  - Blender creates a packed five-layer splat preview. Its normalized blend
    equation and one-repeat-per-eight-cells detail scale are explicitly marked
    as preview assumptions because exact engine interpolation and UV scale are
    not yet proven;
  - `vz_my0` imports as 78,961 vertices and 78,400 quad cells spanning
    approximately `560 x 560 x 192.59` Blender metres at the default scale,
    with five detail images, its RGBA control image, and four auxiliary-grid
    diagnostic images packed into the scene.
- Package-backed navigation meshes:
  - **File > Import > N3 Navigation Package (.pak)** reads each map's `.NAV`
    member as big-endian triangle geometry, three adjacency slots per face,
    and a bounded trailing pair table;
  - all 36 maps pass the exact profile: 26,815 nondegenerate faces, 23,609
    aggregate unique vertices, 21,147 boundary slots, and 59,298 non-boundary
    adjacency slots. Every neighbor is in range, reciprocal, and shares one
    exact triangle edge;
  - all 80,445 source vertex samples are finite, terrain-bounded, and
    sampleable from section 1. 78,409 samples (97.469078%) match the terrain
    exactly; the remaining elevated surfaces are retained rather than
    projected onto the heightfield;
  - the observed face flag is strictly `0` or `1`, but its runtime meaning is
    unassigned. The 112 trailing records are preserved as opaque integer
    pairs because one corpus value disproves a simple face-range
    interpretation;
  - Blender creates a non-rendering in-front wire overlay raised `0.05`
    Blender units to prevent z-fighting. Face index, flag, and all three
    adjacency slots survive as face-domain attributes.
- Package-backed camera-state previews:
  - **File > Import > N3 Camera Package (.pak)** imports bounded static
    eye/target/FOV samples from `USER_*.CAM` members by default. Shared
    `DEFAULT.CAM` samples are opt-in and the empty `DEFAULT_.CAM` profile is
    retained without creating an object;
  - all 108 camera members in the 36 observed level packages pass the bounded
    reader. The 72 nonempty members contain 6,554 recognized 109-byte states,
    including 1,982 user/map states. Recognized states account for 714,386 of
    758,353 nonempty payload bytes (94.202304%);
  - the recovered fields are finite eye and target positions plus a
    `0.005`-quantized FOV candidate ranging from approximately `0.1` to
    `1.265` radians. Three small integer controls and two additional finite
    scalars remain metadata rather than receiving invented meanings;
  - Blender applies the established `(x, -z, y)` preview conversion, points
    each camera's local `-Z` axis at its target, and uses the FOV candidate as
    an explicitly unverified preview angle. No Actions, keyframes, inferred
    timing, category meanings, or clip-plane values are created;
  - state offsets, run indices, controls, state/tail hashes, source identity,
    and a hashed manifest of every opaque gap survive save/reopen as custom
    properties.
- Package-backed prop-attribute grids:
  - all 36 level packages contain the same 136,478-byte
    `PROPATTR.BSATTR`. The strict version-100 profile contains 359 unique
    `.SKIN`-named records, and every name resolves exactly through
    `SKINLIST.DAT`;
  - each record stores four opposing extent counts, one unassigned `u32`, a
    byte-grid width/height, and exactly `width * height` values. Every record
    satisfies `width = e0 + e2 + 1` and
    `height = e1 + e3 + 1`;
  - the 119,847 aggregate cells use only values `0`, `1`, `2`, and `5`.
    Their runtime meaning and the fifth integer remain unassigned;
  - 342 of 354 records with an available same-named model match the four
    model X/Z bounds rounded to 100-source-unit cells exactly. The other 12
    differ by one boundary cell, so the spatial interpretation is retained
    as an **Inferred** model-bounds correlation rather than applied as
    collision;
  - 69,863 of 159,450 observed placements (43.814989%), spanning 351
    attribute-bearing skin names, resolve to these records. Missing records
    are reported as unavailable metadata, not treated as zero-valued grids;
  - the level importer creates packed non-color false-color diagnostic images
    only for attribute records used by that map. Record offsets, extents,
    dimensions, raw/signed unassigned values, value counts, and payload hashes
    survive save/reopen, but no collision, avoidance, or gameplay behavior is
    applied.
- Package-backed level placement previews:
  - **File > Import > N3 Level Package (.pak)** combines textured terrain,
    the validated navigation overlay, and static props referenced by the same
    resource package;
  - the shared `SKINLIST.DAT` catalog is parsed as exactly 749 fixed 184-byte
    records. Global skin IDs and bounded `.SKIN` names are assigned while the
    remaining 116 bytes per record stay opaque;
  - `.BSMAP` section 15 is an exact active global-skin-ID list. Section 5
    contains a count, fixed 32-byte placement records, and a preserved
    variable opaque tail;
  - all 159,450 placements across the 36 observed maps use section-15 IDs and
    resolve through `SKINLIST.DAT` to package `.skin` member names. Position,
    instance ID, skin ID, packed transform bytes, spatial key, parent/link ID,
    and source-Y bits are retained per Blender object;
  - 158,557 placements resolve through the complete marker-1 static
    model/material profile. The other 893 placements, spanning 14 catalog
    skin names, remain named issue-bearing cube markers rather than being
    omitted;
  - proven source positions use the established `(x, -z, y)` conversion.
    Static geometry is shared through Blender collection instances rather than
    duplicated for every placement. Unsupported static assets remain visible
    as named cube markers instead of being dropped;
  - the first packed byte is previewed as yaw over 256 turn steps and the next
    three nonzero bytes as XYZ scale divided by 50. These transforms are
    explicitly marked **Inferred**, can be disabled in the import operator,
    and preserve the original bytes. Zero scale components retain identity
    scale rather than making evidence disappear;
  - 196 observed source-Y values near float `2^31` are classified as special
    states. Their original float bits remain metadata and Blender uses a
    terrain-sampled preview height where possible. Parent/link IDs and
    section-5 trailing data remain unapplied metadata;
  - `vz_my0` imports 1,841 linked prop instances across 13 used static assets,
    no fallback markers, a 275-face/253-vertex navigation overlay, and nine
    packed prop-grid diagnostics referenced by 733 placements. The resulting
    scene saves and reopens with all template collections, packed textures,
    instance links, navigation attributes, prop-grid hashes, and placement
    metadata intact.
- Loose animation-adjacent `.ba` companions:
  - all 13 observed loose files pass bounded header/name classification;
  - they remain inspection-only and are not silently promoted to the strict
    package-backed character profile.
- Map/level research surfaces:
  - `.set`, `.earth`, and `.mete` files have forensic summaries for size,
    hashes, header candidates, alignment, and printable-run locations;
  - paired `*_res.pak` / `*_tex.pak` summaries report counterpart presence,
    sizes, first-word candidates, and the observed shared words 1–3;
  - `.BSMAP` height geometry, evidence-backed terrain material previews,
    static resource-package libraries, `.NAV` triangle meshes, and bounded
    static camera-state samples can be imported independently. Terrain,
    navigation, and section-5/section-15 semantic prop placement can also be
    combined. Sections 2, 3, 6, and 19 plus `PROPATTR.BSATTR` now have strict
    lossless grid readers, but collision, prop-grid runtime meanings, complete
    camera category/timing semantics, events, parent/link behavior, navigation
    face-flag meaning, and the remaining map sections are not assigned.

Complete reconstructed levels, package extraction, and export are not
implemented. The current level workflow covers textured heightfields and
static-prop placement plus the independent `.NAV` mesh. Package members are
read in memory; the codecs remain independent from Blender so future verified
readers and writers do not couple binary format logic to the UI.

Further map research is currently deferred in favor of animations and
attachments. The backlog includes remaining `.BSMAP` sections, exact terrain
blending, placement parent/event semantics, navigation flags, prop-grid
runtime meanings, camera timing/categories, and `.set`/`.earth`/`.mete`
semantics. The complete list and restart criteria are in
[the project roadmap](docs/ROADMAP.md).

These results do not satisfy the complete milestone exits in the authoritative
[Blender asset-authoring roadmap](https://github.com/WK2D/N3-Ninety-Nine-Nights-Recomp/blob/main/docs/BLENDER-MODDING.md).
The complete loose `.bm` and `.skin` corpora now pass their bounded structural
readers. Representative `Fx`/Prop/Sky/root visual comparisons, `.skin`
secondary material structures and shader semantics, complete dependency
resolution, and in-game evidence remain open.

## Export boundary

No export operator is registered, and no native N3 writer is implemented. A
native writer must not be enabled until a named profile passes byte-identical
unmodified round trips across its complete private corpus, modified-output
reparse, mod validation, staging, and isolated in-game comparison.

A future constrained exporter will write author-owned replacements beneath
`mods/<id>/files/data/` and a deterministic `n3-blender-export.json` beside
`mod.toml`. Its envelope is owned by the recomp's
[version 1 JSON Schema](https://github.com/WK2D/N3-Ninety-Nine-Nights-Recomp/blob/main/docs/schemas/n3-blender-export-v1.schema.json).
The current recomp stager deliberately does not consume that optional receipt.
The addon must never write to an owned extraction or `out/game/`.

## Install and release policy

Release ZIPs stay local in the ignored `dist/` directory: do not commit,
upload, attach to releases, or redistribute them. A CI-candidate ZIP is only a
packaging check, not a release. Version `0.14.1` is an ungated candidate, not
evidence of a completed release. Published or otherwise completed release
versions are immutable; never replace an existing release ZIP or reuse its
version for changed content. The [release procedure](docs/RELEASE.md) specifies
the prerequisite corpus evidence and pinned Blender 5.2.2 checks.

After those gates pass, install the locally built ZIP from Blender's
**Edit > Preferences > Extensions > Install from Disk**, then use
**File > Import > N3 Level Package (.pak)**,
**N3 Character Package (.pak)**, **N3 Static Resource Package (.pak)**,
**N3 Terrain Package (.pak)**, **N3 Navigation Package (.pak)**,
**N3 Camera Package (.pak)**, **N3 Model (.bm)**, or
**N3 Model Descriptor (.skin)**. The separate **N3 Detached Attachment Preview
(.pak)** is a diagnostic only, never automatic bone binding.

The character importer defaults to three representative candidate Actions.
Choose **Selected Indices** and enter zero-based indices/ranges such as
`0,2-5`, or explicitly choose **All Source Clips**. In Blender, select the
armature and switch Actions in the Dope Sheet's Action Editor. Direct source
clips are named `<candidate> Clip_###`; these are stable index labels, not
recovered game names.

## Development

Run the pure-Python codec tests:

```powershell
python -m unittest discover -s tests
```

Run the Blender integration smoke test with isolated Blender user directories:

```powershell
& .\tools\test_blender.ps1
```

This requires exactly Blender 5.2.2. The release procedure also covers the
separate ZIP build and isolated installed-extension smoke test.

Validate or summarize a local loose asset without Blender:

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

See [the format notes](docs/FORMATS.md) for observed structures and evidence
limits, and [the project roadmap](docs/ROADMAP.md) for active animation and
attachment work plus deferred map tasks.

## Content policy

Do not commit or distribute extracted game files, modified retail assets, disc
images, executable translations, or caches. Local extracted files are research
fixtures only. Imported `.blend` files may contain packed decoded textures and
must remain local unless every embedded asset is independently redistributable.
The addon and exporter receipt do not grant redistribution rights.

The add-on source is licensed under [GPL-3.0-or-later](LICENSE).
