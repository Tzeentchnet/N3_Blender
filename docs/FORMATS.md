# N3 asset format notes

These notes describe structures **Observed** in the locally owned loose corpus.
They are implementation evidence, not a claim that every packed resource uses
the same schema. Interpretations marked **Inferred** require additional corpus
or in-game evidence.

## Active research focus

Format work now prioritizes complete package-backed character animation
coverage and evidence-backed attachment relationships. In this project,
attachments are separate weapon, accessory, or secondary-model assets bound
to armature bones or sockets. No socket meaning or attachment transform has
yet been recovered, and names alone are not sufficient to create parenting.

Existing map profiles remain supported and regression-tested. New map-format
research is deferred and logged in [the project roadmap](ROADMAP.md).

## `.bm` models

Values are big-endian unless stated otherwise.

### File header

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `u32` | Header size, `0x14` or `0x18` |
| `0x04` | `u32` | Signature/version marker, `0x14AD` |
| `0x08` | `u32` | Observed constant, `15` |
| `0x0C` | `u32` | Mesh-record count |
| `0x10` | `u32` | Profile marker: `1` for loose/static models, `2` for validated skinned character models |
| `0x14` | `u32` | Present only in the `0x18` header; observed as `0` or `1` |

### Mesh records

Records begin with an observed `0x18`, `0x6C`, `0x70`, or `0xB0`-byte header.
Known fields common to every variant are:

| Relative offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `u32` | Record header size |
| `0x04` | `u32` | Record flags |
| `0x08` | `u32` | Observed constant, `1` |
| `0x0C` | `u32` | Primitive mode: `3` triangle list, `4` triangle strip |
| `0x10` | `u32` | Vertex count |
| `0x14` | `u32` | Triangle count for mode `3`; index count for mode `4` |
| `0x70` | `12*f32` | Row-major 3x4 local transform in `0xB0` records |

Compact records do not contain the transform range. The Blender preview uses
identity and emits an explicit warning rather than claiming a verified
transform. Every header is followed by two length-prefixed, NUL-terminated
ASCII strings, a material count, and fixed-size material records.

Each `0x850`-byte material record contains:

| Relative offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x000` | `char[255]` | NUL-terminated material name |
| `0x0FF` | `u8` | Unresolved material-name tail/flag |
| `0x100` | `4*f32` | Ambient color |
| `0x110` | `4*f32` | Diffuse color |
| `0x120` | `4*f32` | Specular color |
| `0x130` | `f32` | Specular power |
| `0x134` | bytes | Unknown material/texture metadata |
| `0x150` | `char[7][255]` | NUL-terminated texture names |

Vertex streams repeat this header followed by `vertex_count` elements:

```text
u32 format
u32 semantic
u32 semantic_index
element data...
```

Stream declarations observed in the loose and character corpora are:

| Declaration | Element | Interpretation |
| --- | --- | --- |
| `(2, 0, 0)` | `3*f32` | Position |
| `(2, 3, 0)` | `3*f32` | Normal |
| `(1, 5, 0)` | `2*f32` | UV |
| `(6, 2, 10)` | `2*u16` | One palette index plus padding in the validated skinned profile |
| `(6, 2, 20)` | `2*u16` | Two palette indices |
| `(7, 2, 40)` | `4*u16` | Four palette indices |
| `(1, 1, 0)` | `2*f32` | Two skin weights |
| `(3, 1, 0)` | `4*f32` | Four skin weights |

Seven Fx records contain a 92-byte opaque trailer after their position stream.
The reader retains it and validates the following normal declaration.

The declaration `(0, 0, 999)` terminates vertex streams. Indices are
big-endian `u16`. Optional unknown data may occur between records in some
breakable models; the reader bounds and retains it by validating the next
record header. Unknown bytes between the final record and the last 24 bytes are
also retained. The final 24 bytes contain two `float3` values observed as the
file bounding box.

All 187 observed loose `.bm` files parse into 231 mesh records. This includes
three zero-mesh placeholders, two `0x14` file headers, 24 compact mesh records,
seven files with the nonzero unresolved header field, and six format-7 streams.
This closes the loose-corpus structural parsing gate; it does not establish
visual correctness for every asset family.

Marker-2 character records append a counted array of length-prefixed bone names
after each index buffer. The `10`, `20`, and `40` declaration values encode
one, two, and four active influences respectively. One-influence streams have
an implicit weight of `1.0`; two- and four-influence streams have a matching
float stream. The reader requires finite nonnegative weights with an observed
sum within `0.99..1.01`, stores the source values, and exposes normalized
weights. Active palette indices must be in range.

The selected `C_LP_KF1` profile validates all seven records and all 12,527
vertices: five records use two influences, the facial record uses four, and
the eye-cube record uses one. Every palette name resolves uniquely against its
75-bone character animation. The large bytes after the final palette remain
opaque source data; no writer exists.

Import uses each record's base geometry but retains source bytes, SHA-256,
profile version, byte order, inter-record bytes, and final opaque bytes in the
read-only representation. No serializer exists.

The `(x, -z, y)` Blender conversion, `0.01` default scale, normal treatment,
and UV vertical flip are **Inferred** working hypotheses. They require
representative Fx, Prop, Sky, and root comparisons from multiple viewpoints and
an in-game reference capture before they can be called verified.

## `.skin` dependency/material descriptors

Values used by the bounded reader are big-endian. The observed prefix is:

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `u32` | Observed zero |
| `0x04` | `u32` | Version, `0x1004` in 215 files and `0x1003` in one |
| `0x08` | sized ASCII | Exactly one safe `.bm` model reference |

The model reference is followed by an observed group count of `1` and a
material-slot count. Each primary material pass then contains a sized `.fx`
effect name, a bounded texture-reference array, a bounded named-parameter
array, and an opaque tail ending at the next primary pass.

The reader recognizes only records whose names, type codes, payload sizes, and
finite float payloads agree with the complete corpus. Observed payload families
are:

- float4: codes `0x18`–`0x1A`, `0x20`–`0x22`, and `0x26`–`0x28`;
- float: codes `0x1B`, `0x1D`, `0x23`–`0x25`, and `0x29`;
- named zero-payload markers: codes `0x2A`–`0x2C`.

All 216 loose files parse. They contain 216 model, 261 effect, and 303 texture
references plus 632 recognized parameter records. Exactly 259 effect records
parse as primary material passes, matching the summed material-slot counts;
those primary passes contain 618 parameters in their explicit arrays. The
remaining 14 recognized parameters occur in four files inside the byte tails
of their containing primary passes. Two effect and five texture references
also occur in pass tails. These records are exposed separately as
`tailParameters` and `tailReferences`; they are not promoted to invented
secondary passes or applied to shaders. The reader preserves every unassigned
region as bounded opaque offsets and retains the source bytes.

Windows-style case-insensitive dependency resolution currently finds 173 model
references, three effect files, and 149 mapped `.36t` textures uniquely in the
loose tree. The other references remain explicit unresolved metadata. For all
173 descriptors whose model dependency resolves, the material-slot count
equals the referenced `.bm` record count. Blender therefore attaches primary
pass metadata to model objects/materials in observed record order under the
explicit profile label `record-order-observed-v1`.

For the validated package-backed character profile, ordered passes also drive a
bounded Principled preview:

- the first non-special texture is base color;
- `_NORMAL`/`_N` suffixes are non-color data connected through a Normal Map
  node;
- `_SPEC`/`_SPE` suffixes are non-color specular data only when the pass also
  contains named specular parameter evidence;
- `MaterialDiffuse` may initialize the base-color value;
- cubemaps, reflection powers, bump powers, and unproven effect behavior remain
  metadata.

This is the versioned `principled-evidence-v1` preview, not a recreation of the
game shader.

## `.36t` textures

The first `0x1000` bytes form a header:

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `u32` | Decompressed payload size |
| `0x04` | `u32` | Stored payload size |
| `0x08` | `u32` | Observed header version, `0x00030001` |
| `0x18` | `6*u32` | Xenos texture fetch descriptor |
| `0x1000` | bytes | zlib stream, or raw tiled payload when both size fields match |

Loose textures use a strictly bounded zlib stream. Packed character texture
members use an observed raw profile where the stored and decompressed sizes
match exactly. The resulting payload contains Xbox 360 tiled texture data. The fetch
descriptor supplies pitch, format, endian mode, dimensions, swizzle, and
packed-mip state. Dimension `2` uses the Xenos 3D 11/11/10-bit
width/height/depth layout and 32x32x4-block tiling; dimensions `1` and `3` use
the 13/13-bit 2D size layout. The current decoder supports:

- `2`: R8 / `8`
- `6`: RGBA8 / `8_8_8_8`
- `10`: RG8 / `8_8`
- `18`: DXT1 / BC1
- `19`: DXT3 / BC2
- `20`: DXT5 / BC3

Only a two-dimensional mip-zero preview is imported. Smaller mip levels may be
present after its storage in the decompressed payload. The current path decodes
all 1,047 observed loose textures: 1,010 2D images, slice zero of 36 volume
textures, and face zero of one cube texture. Volume depth and cube face count
remain explicit metadata. Complete mip ranges, full volume/cube/array import,
color space, and representative in-game presentation remain open gates.

Decoded RGBA preview bytes are encoded to PNG in memory and attached as packed
Blender file images. This is a persistence envelope, not a native `.36t`
writer. The Blender smoke test saves and reopens a scene, then compares packed
pixel values to the decoded source preview; generated-only image buffers are
not considered a successful import because Blender otherwise reopens them as
black.

## `.ba` companions and character animation

All 13 observed loose `.ba` files share the big-endian candidate prefix
`0x18`, `0x244D`, `0x0C`. Their fourth word and following records vary. A
bounded classifier records up to eight header words and identifier-like
NUL-terminated markers; it accepts the observed 28-byte placeholder.

Names such as root/bone-like identifiers and shader-like content coexist in
the corpus. The format is therefore kept unclassified. No animation frames,
keys, hierarchy, timing, or rendering semantics are inferred. Tests of header
words as name counts, fixed record sizes, and offset tables did not validate
across the 13-file corpus.

Package-backed character files use a separate strict profile,
`n3.ba.character-v1`:

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `u32` | Header size, `0x18` |
| `0x04` | `u32` | Signature, `0x244D` |
| `0x08` | `u32` | Field marker, `0x0C` |
| `0x0C` | `u32` | Clip count |
| `0x10` | `u32` | Bone count |
| `0x14` | `u32` | Track/interpolation profile, observed `2` |
| `0x18` | `clip_count*u32` | Per-clip frame counts |

Each bone then contains two 255-byte fields, a 4x4 inverse-bind matrix, 30
floats containing a validated default local transform profile, and one track
record per clip. The first fixed field begins with the NUL-terminated bone
name. The second begins with the NUL-terminated parent name; it is empty for
the root. Bytes after each terminator are retained as uninitialized/stale
padding rather than interpreted. Across all 3,109 bones in the 49 unique
strictly supported animation payloads, every parent name agrees with the
hierarchy independently recovered by bind composition.

A track contains:

```text
u32 mode                       // observed 2
u32 translation_key_count
repeat { u32 frame; float3 value; }
u32 rotation_key_count
repeat { u32 frame; float4 quaternion_xyzw; }
u32 scale_key_count
repeat { u32 frame; float3 value; }
```

Keys are finite, nondecreasing, and strictly bounded by the clip frame count.
Repeated frame indices are observed and preserved in source order. A key count
can therefore exceed the number of frame slots; the old `key_count <=
frame_count` assumption incorrectly rejected 14 otherwise recoverable
character candidates. Sampling an exact repeated frame currently uses the
last source key at that frame. Runtime duplicate-key semantics remain
unverified.

The selected main `C_LP_KF1.BA` consumes every byte as 75 bones, 162 clips,
8,820 aggregate source frames, 16,369 translation keys, and 174,249 quaternion
keys. Its menu companion independently yields the same ordered 75 bones and two
clips.

### Character animation corpus and linkage

The complete owned package corpus contains 36 paired character resource and
texture package families. Character resource packages contain 3,122 `.skin`,
2,033 `.bm`, 809 `.bin`, and 685 `.ba` members. One descriptor is outside the
strict `.skin` profile, leaving 3,121 deterministic descriptor/model
candidates.

The 685 `.ba` members collapse to only 67 distinct SHA-256 payloads. The
strict profile accepts 565 member occurrences representing 49 unique payloads
and 40 distinct `(bone_count, clip_count)` pairs. Across those unique payloads
it recovers:

- 3,109 bones;
- 2,349 clips;
- 147,179 aggregate source-frame slots;
- 294,662 translation keys;
- 2,959,561 quaternion keys;
- zero observed scale keys.

The scale-key count field remains structurally required and supported even
though every strictly supported owned-corpus payload currently stores zero.
Of the 18 distinct rejected payloads, 11 contain unexplained trailing data
after otherwise traversable tracks and seven use inverse-bind matrices outside
the current orthonormal-affine hierarchy profile. They remain explicit
unsupported profiles; neither is skipped or accepted through a fallback.

Animation linkage is filename-derived but now recorded explicitly on every
candidate:

1. replace the exact resolved `.bm` suffix with `.BA`;
2. only if that is missing and the model stem ends in digits, remove all
   trailing digits and try `.BA` again;
3. reject an ambiguous case-insensitive result without trying to bypass it.

Across the 3,121 candidates, 173 resolve by exact model stem, 150 by the
numeric-suffix fallback, and 2,798 have no linked animation. These 323 links
target 245 distinct package members. Twenty-six members are shared by multiple
model variants: 12 have two links, two have four links, and 12 have six links.
The other 440 `.ba` members are not linked by a parsed descriptor/model
candidate and remain package inventory rather than silently assigned.

All 323 linked candidates have their required texture dependencies. The
current complete marker-2 model, weights, palette, and strict-animation gate
accepts 105 candidates: 62 exact links and 43 numeric-suffix links. The other
218 fail explicitly in model parsing/classification (115 unsupported model
headers, 61 marker-1 models, 21 unsupported mesh records, and 21 weight streams
without bone indices). No linked candidate needs an animation-parser fallback.

Inverting each inverse-bind matrix gives a global rest transform. For every
non-root bone, exactly one preceding bone satisfies
`local_rest * parent_global == global_rest` within `1e-3`; the worst selected
corpus error is below `8e-6`. This recovers the complete hierarchy under
`bind-composition-v1` without guessing parents from names.

The files do not contain proven semantic clip names or a proven frame rate.
The Blender preview maps one source frame to one Blender frame and records an
unverified 30 FPS hint. Import modes are:

- `NONE`: rig and materials without Actions;
- `REPRESENTATIVE`: explicitly labeled metric-selected idle, locomotion, and
  action *candidates*;
- `SELECTED`: a validated zero-based list/range expression such as `0,2-5`;
- `ALL`: every source clip in index order.

Direct clips use deterministic neutral names such as `Clip_000`.
Representative selection uses the lowest-motion looping body clip for idle,
strongest low-loop-error leg motion for locomotion, and highest-motion
action-length clip for action. For `C_LP_KF1`, these are clips 2, 33, and 13.
Neither naming mode claims original game-state semantics.

The recovered transforms use row-vector matrices with translation in the final
row. Stored quaternions are XYZW; their normalized rotation matrices are
transposed to the source row-vector convention. Blender Action generation
converts each complete source global pose. Blender's actual edit-bone rest
matrix is not assumed to equal the converted source bind matrix: each pose is
rebased as `source_pose * inverse(source_rest) * blender_rest` before Blender's
parent-aware rest/pose conversion derives the local pose basis. This preserves
the source deformation transform even when Blender canonicalizes a bone's
display axis or roll. Nonidentity quaternion, bind-basis, and two-bone
hierarchical regressions guard these conversion steps. In the selected private
character fixture, a bind-equivalent source clip now evaluates within
`1e-6` metres of the undeformed mesh.

Blender 5.2 stores these curves in layered Action channel bags. The adapter
walks that representation explicitly and forces every generated key to
`LINEAR`; the removed legacy `Action.fcurves` path is not used as a false
success. Varying transform channels are sampled at every integer source frame.
Constant channels are keyed at the clip endpoints, preserving a complete
Action frame range while reducing redundant keys.

The full `C_LP_KF1` all-clip background validation on Blender 5.2.2 creates
162 ordered Actions, 121,500 F-curves, and 5,120,703 keyframes. Import takes
35.658 seconds; the 48,509,105-byte `.blend` saves in 0.779 seconds and reopens
in 0.581 seconds. A separate 91-bone/43-clip profile also passes save/reopen.
These are local performance measurements, not format semantics.

### Animation types, signals, and notify status

Owned loose game data contains AniTool authoring/schema tables separate from
the package-backed transform tracks:

- `animtype.h` defines four attribute values and 27 animation types, including
  stand, walk, run, hit, fall, attack, jump, victory, defense, dash, and stun;
- `animid.txt` exposes the small authoring ID labels Non, Stand, Attack, Walk,
  and Run;
- `signaltype.h` and the AniTool-generated `signalid.txt` define 42 signal
  kinds numbered 0 through 41.

The signal schema includes Hit, Particle, Sound, Input, FX, Linked Particle,
Show/Hide Weapon, Shoot Projectile, Show Trail, physics, weapon
throw/morph/return, linked FX, terrain particle, AI control, dash trail,
charge, rotate, and special-camera records. Parameters include frame-like
values (`Length`, `Go to Frame`, `KeyPress Frame`, and `Change Gravity Frame`),
animation type/index references, bone indices, weapon groups, effects,
particles, sounds, and attack values. This is strong evidence that the game
has animation-associated event/notify behavior.

It is not yet evidence for a per-clip binary record:

- the selected 162-clip `.ba` consumes every byte as skeleton and transform
  tracks;
- its two fixed strings are bone and parent names, not event labels;
- character packages expose only `.skin`, `.bm`, `.bin`, and `.ba` member
  families, and no event-named companion extension;
- 11 unique `.ba` payloads have trailing bytes, but no bounded signal grammar,
  type table, clip-index table, or link to the AniTool schema has been proven;
- no runtime/source path currently links signal records to a package member
  and source clip index.

Accordingly, Actions explicitly record
`n3.animation.notify_markers_assigned = false`, and the importer creates no
timeline markers. The next format work must:

- establish track-mode-2 interpolation, source timing, loop behavior, and
  root-motion conventions from structural or runtime evidence;
- locate and decode the per-animation signal payload, then prove its
  character/member/clip linkage before creating markers;
- validate bind/pose conversion across characters with different hierarchies,
  palette layouts, and scale tracks.

### Custom-animation writer prerequisites

The read grammar and all-clip Blender preview do **not** authorize a `.ba`
writer. Future custom-animation mod support requires a separately versioned
writer profile that proves all of the following:

1. mode-2 interpolation at arbitrary subframes, including repeated-frame key
   ordering and quaternion sign/canonicalization behavior;
2. exact frame-count, duration, end-frame, loop, transition, root-motion, and
   source-rate conventions;
3. the mapping from semantic animation types/indices and signal records to the
   correct character package member and clip index;
4. preservation rules for both fixed-field padding regions, all 30 bind
   metadata floats, absent/constant channels, and every supported matrix;
5. an explicit rejection or separately decoded profile for the 11 trailing
   payloads and seven non-orthonormal-bind payloads;
6. byte-identical parse/serialize round trips across all 49 unique payloads in
   the named strict corpus, without normalizing harmless source differences;
7. reparsing of intentionally edited output plus Blender/background tests for
   hierarchy, deformation, frame bounds, and signal linkage;
8. mod validation, staging beneath `mods/<id>/files/data/`, a conforming
   `n3-blender-export.json` receipt, and isolated in-game validation.

Until those gates pass, custom Actions remain Blender authoring data only.
The add-on registers no `.ba` export operator and does not present a
success-shaped native payload.

No field currently establishes that a weapon, accessory, or secondary model
belongs to a particular bone. Attachment research must first recover both an
asset relationship and an attachment-local transform. Repeated bone or asset
names may be recorded as candidates, but do not justify Blender parenting,
constraints, socket labels, or fabricated weights.

## Package container

521 of 522 observed `data/PackedResources/*.pak` files use one bounded
read-only container profile:

| Region | Observed meaning |
| --- | --- |
| `0x00` | Big-endian decompressed size |
| `0x04..0x7FF` | Zero reserved outer header |
| `0x800` | Strict zlib stream |
| after zlib EOF | Zero alignment padding |

The decompressed stream starts with a big-endian entry count followed by
`0x10C`-byte records:

```text
char name[256]   // NUL-terminated safe relative path
u32 flags        // observed zero
u32 offset       // 0x800-aligned
u32 size
```

The reader validates output size, reserved bytes, zlib EOF, safe names,
alignment, bounds, and non-overlap. All 63,127 entries in the shared profile
pass. Seventy-six duplicate case-normalized names remain explicitly ambiguous.
`portrait_cache.pak` is a different profile and is rejected. The API exposes
bounded in-memory member reads only; there is no extraction or writer API.

Paired `*_char_res.pak` and `*_char_tex.pak` containers support deterministic
character inventory. The first fully recoverable owned-corpus target is
`C_LP_KF1` in the sorted `awed_char_res.pak` pair. Seven required DXT textures
resolve; two absent cubemap references are retained as optional reflection
metadata.

Paired `*_res.pak` and `*_tex.pak` containers also support a bounded static
resource-library profile. Every valid `.skin` member is parsed in memory, its
model reference is resolved case-insensitively to one unambiguous `.bm`
member, and its texture references are mapped from `.dds` to `.36t` members.
Unsafe, missing, and duplicate-normalized references remain explicit. Only
marker-1 models are accepted by the static Blender adapter; marker-2 assets
remain assigned to the rigged-character path.

Across all 36 observed `*_res1_res.pak` level-resource pairs, the inventory
finds 3,737 valid descriptor/model candidates. Every corresponding model
parses as marker `1`, totaling 7,849 mesh records and 13,773,449 vertices.
Forty-seven additional `.skin` members fail the currently proven descriptor
grammar and remain explicit `skin-parse` issues; no package or resolved model
fails its bounded reader. Twelve valid candidates retain missing required
texture references, 43 have unequal model-record/pass counts, and 547 `.bm`
members have no resolved descriptor. These figures prove bounded inventory
coverage, not semantic placement or complete texture/shader presentation.

The first complete private-corpus fixture for this profile is
`vz_my0_res1_res.pak` with its texture sibling. It contains 16 resolvable
descriptor/model pairs, 36 aggregate mesh records, and 16 referenced texture
members. Fifteen models have equal model-record and descriptor-pass counts.
`P_OC_HW00.BM` has seven records for four passes, so its geometry is retained
while ordered pass assignment is disabled and surfaced as an explicit issue.
The Blender profile is therefore an **unplaced model library**, not a level
scene. Embedded model transforms are applied exactly as in loose `.bm`
preview; no package-level placement transform is inferred.

## `.BSMAP` terrain heightfields

All 36 observed level `res1` packages contain one `.BSMAP` member with the same
big-endian header profile:

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `char[4]` | `FCM\\0` |
| `0x04` | `u32` | Version `101` |
| `0x08` | `u32` | Profile flags `0x001BFFFF` |
| `0x0C` | `u32` | Section count `20` |
| `0x10` | `20*u32` | Strictly increasing section offsets |

The first section starts at `0x60`. Section 0 begins with repeated
`u32 byte_length; char dds_name[byte_length]` records, followed by a 16-byte
opaque tail in every observed file. Its 216 texture references all resolve
uniquely, after `.dds -> .36t` suffix replacement, in the paired texture
packages. Their layer order, blend weights, UV scale, and shader behavior are
partially assigned by the section-16 and control-texture correlation below.

Section 1 is a bounded terrain grid:

```text
u32 cell_width
u32 cell_height
u32 payload_size
u16be height[(cell_width + 1) * (cell_height + 1)]
```

`payload_size` equals the exact height-array byte count in every map. Across
the corpus this yields 5,798,636 vertices and 5,771,200 cells. Source X/Z cell
spacing is 200 units and each stored height is one source Y unit. This is
cross-validated rather than inferred from appearance: section 17 contains
1,666,067 finite positions across 30 maps, and their Y values match bilinear
section-1 samples at `(X / 200, Z / 200)` with mean absolute error about 1.02
source units, 95th-percentile error about 4.15 units, and no structural
failures. Section-17 record meanings remain otherwise unassigned.

Seven height samples use `0xFFFF`. They occur as isolated values beside
near-zero terrain and are treated as missing sentinels. The Blender preview
keeps their source value in an integer point attribute, places the disconnected
preview vertex at height zero, and omits every adjacent cell so no 655.35-metre
spike is created.

Sections 2 and 3 share an exact per-terrain-vertex grammar:

```text
u32 cell_width
u32 cell_height
u32 payload_size  // (cell_width + 1) * (cell_height + 1) * 4
u32be value[(cell_width + 1) * (cell_height + 1)]
```

All 36 maps match their section-1 dimensions and exact payload size, yielding
5,798,636 values in each section. Section 2 has 130 aggregate unique values.
Exactly 4,059,009 values are `0xFFFFFFFF`; every other value has a zero high
byte and low 24-bit grayscale or tinted RGB data. `0x00FFFFFF` accounts for
1,134,579 values. The structure and channel distributions support a bounded
low-RGB color preview, but do not establish whether the runtime uses it as
lighting, tint, baked color, or another quantity.

Section 3 has only 16 aggregate values and is zero at 5,743,271 of 5,798,636
vertices (99.045206%). Nonzero data occurs in only four maps and does not have
a demonstrated relationship to height, material, or navigation, so it remains
an opaque typed `u32` grid.

Sections 6 and 19 share a second exact grammar:

```text
u32 kind         // observed 1
u32 width        // section-1 cell_width * 2
u32 height       // section-1 cell_height * 2
u8 value[width * height]
```

Each section contains 23,084,800 aggregate values. Section 6 uses only
`0, 1, 2, 4, 8, 16`, consistent with independent flags but not sufficient to
name them. The full grid is 18.135106% value `0` and 80.949239% value `2`;
in contrast, sampling section 6 at all 26,815 `.NAV` face centroids yields
96.058176% value `0` and 0.827895% value `2`. This proves a strong spatial
association with navigation coverage. It does **not** prove that any value is
walkable, blocked, collision, slope, or pathfinding state. Section 19 uses
only `0, 1, 2, 3, 4, 17, 18, 19, 20`, is overwhelmingly zero, and remains
semantically unassigned.

Blender stores section 2 low RGB as a point-domain color attribute while
preserving its high byte separately. Applying it as a multiplicative material
preview is opt-in. Sections 2, 3, 6, and 19 are also packed into non-color,
channel-packed diagnostic PNG images with exact source-payload SHA-256,
dimensions, channel mapping, and unassigned-semantics metadata. These images
use fake users and survive save/reopen even when no material consumes them.

Section 16 is a material-index raster:

```text
u32 kind             // observed 2
u32 width            // observed 512
u32 height           // observed 512
u8 material_id[width * height]
u8 opaque_tail[20]
```

Every map has exactly five unique or available detail-material IDs. The
filename families and section values form a consistent global catalog:
`TILE_AB_00..04 -> 0..4`, `CS -> 5..9`, `FM -> 10..14`,
`FR -> 15..19`, `GV -> 20..24`, `MP -> 25..29`, `OC -> 30..34`,
`PL -> 35..39`, and `TILE_VF_02 -> 40`. Each section-16 value is represented
by one of that map's first five section-0 texture references.

The first five references always resolve to 512-square DXT3 detail textures.
The sixth reference is named after the `.BSMAP` member and always resolves to
a 512-square RGBA8 control texture. With its rows vertically reversed, the
strongest control channel maps `R/G/B/A` to detail layers `1/2/3/4`; layer 0
is dominant while every channel is below `128`. That rule agrees with the
section-16 material ID at 8,994,043 of 9,437,184 pixels across all 36 maps
(95.304309%). The vertically flipped orientation is the best of all eight
axis/flip candidates for every nonuniform map.

This proves texture roles, reference order, channel order, and control
orientation. It does not prove the exact runtime interpolation equation or
detail-texture UV frequency. Blender therefore labels its normalized
`base = 1 - max(R,G,B,A)` five-layer material and eight-cell repeat as a
preview profile, keeps control data non-color/channel-packed, and exposes the
scale node for adjustment.

The Blender adapter creates a smooth-shaded quad grid at the established
origin and spacing, then applies the existing `(x, -z, y)` axis conversion and
default `0.01` scale. Exact quad triangulation, blend interpolation, detail UV
scale, runtime meanings for the parsed auxiliary grids, sections 4, 7-14 and
18, and collision remain unverified. Camera states use a separate bounded
profile described below. Section 17 is used only for the positional height
cross-check. The terrain-only operator does not place the independently
imported static resource library.

## `SKINLIST.DAT` and `.BSMAP` static-prop placement

Every observed level `res1` package contains the same 137,820-byte
`SKINLIST.DAT` member (SHA-256
`84789c70df5a783f5b302dcca0f8e4e4efbeea7a2ce5d09d5dedc3285860c3ba`).
It is a global catalog rather than a per-map placement stream:

```text
u32 record_count              // exactly 749
record records[record_count]  // exactly 184 bytes each

record:
  u32 global_skin_id
  char skin_name[64]          // NUL-terminated, zero-padded .SKIN member
  u8 opaque_metadata[116]
```

Global IDs are unique but not sequential and exceed the record count. Names
are unique under the package's case-insensitive lookup rules. The reader
retains all 116 unassigned bytes per record and rejects truncated, duplicate,
non-ASCII, unterminated, or unsafe names.

Section 15 selects the catalog IDs active for a map:

```text
u32 active_skin_count
u32 global_skin_id[active_skin_count]
```

Every observed section has the exact declared size and unique IDs. Section 5
is the map-specific placement stream:

```text
u32 placement_count
placement placements[placement_count]  // 32 bytes each
u8 opaque_tail[]
```

Known placement fields are:

| Relative offset | Type | Evidence-backed interpretation |
| ---: | --- | --- |
| `0x00` | `u32` | Parent/link ID, or `0xFFFFFFFF`; relationship semantics remain unassigned |
| `0x04` | `u32` | Unique map instance ID |
| `0x08` | `u32` | Global skin ID from section 15 and `SKINLIST.DAT` |
| `0x0C` | `f32` | Source X |
| `0x10` | `f32` | Source Y, including a bounded special-value family |
| `0x14` | `f32` | Source Z |
| `0x18` | `u8` | Packed yaw preview candidate |
| `0x19` | `u8` | Packed source-X scale preview candidate |
| `0x1A` | `u8` | Packed source-Y scale preview candidate |
| `0x1B` | `u8` | Packed source-Z scale preview candidate |
| `0x1C` | `u16` | Spatial-index key correlated with source X / 100 |
| `0x1E` | `u16` | Spatial-index key correlated with source Z / 100 |

Across all 36 maps, the profile parses 159,450 records. Every skin ID belongs
to its map's section-15 list, resolves through `SKINLIST.DAT`, and names a
`.skin` member in that map's resource package. Instance IDs are unique within
each map. X/Z values are finite and terrain-bounded. Normal Y values track the
terrain with expected pivot offsets.

The section-15 lists contain 2,867 aggregate active-ID entries. A complete
model, descriptor, and texture load for every used catalog name resolves
158,557 placements through the supported marker-1 static profile. The
remaining 893 placements span 14 catalog skin names whose descriptors cannot
enter that profile; the Blender importer emits named issue-bearing markers for
them rather than silently dropping records.

The packed transform interpretation remains **Inferred**:

- the first byte spans all `0..255`, with `0`, `64`, `128`, and `192` common,
  and is previewed as `byte / 256` turns about source Y;
- the final three bytes are equal in 156,000 of 159,450 records (97.8363%),
  strongly supporting XYZ scale. Byte `50` is the most common uniform tuple
  and is previewed as scale `1.0`, so nonzero values use `byte / 50`;
- any zero scale component retains identity scale in Blender. It is never
  allowed to collapse an instance and hide the source evidence;
- source scale axes become Blender `(X, Z, Y)` after the established axis
  conversion. The original four packed bytes remain on every object, and the
  operator can disable inferred yaw and scale entirely.

Exactly 196 Y fields form eight adjacent bit patterns from `0x4EFFFFFA` through
`0x4F000002`, around float `2^31`. They are classified as special height
states, not ordinary world coordinates. Blender preserves the original bits
and uses the section-1 bilinear terrain sample as an explicitly labeled
preview height where available, or zero when no valid sample exists.

The variable section-5 tail ranges from small bounded payloads to more than
60,000 bytes, totals 333,996 bytes across the corpus, and includes strings such
as `PropForItem`. It is hashed and retained as opaque data; no event, parent,
item, or hierarchy semantics are invented. Likewise, non-`0xFFFFFFFF` link
IDs are metadata only and do not create Blender parenting.

The level adapter builds each used supported static asset once and represents
placements as collection instances. This preserves multi-mesh model-local
transforms without duplicating geometry thousands of times. Catalog/package
references that cannot enter the supported marker-1 static profile remain
named cube markers with issue metadata. The `vz_my0` validation scene contains
1,841 linked instances across 13 used assets, no fallback markers, 78,961
terrain vertices, 78,400 terrain cells, the navigation mesh described below,
and nine packed prop-grid diagnostics referenced by 733 placements;
save/reopen retains every instance link, packed texture, grid hash, and
metadata association.

## `.NAV` triangle meshes and adjacency

Every observed level `res1` package contains exactly one map-named `.NAV`
member. Values are big-endian and all 36 members match this bounded layout:

```text
u32 reserved[4]                    // exactly zero
u32 face_count

face faces[face_count]:
  float3 vertices[3]
  u32 flag                         // observed 0 or 1

u32 neighbor[face_count][3]        // face index or 0xFFFFFFFF
u32 tail_record_count
u32 tail_records[tail_record_count][2]
```

The corpus contains 26,815 nondegenerate faces and 80,445 stored vertex
samples, representing 23,609 aggregate unique positions after exact
per-map deduplication. The flag is `0` on 26,284 faces and `1` on 531 faces.
Its runtime meaning is not assigned.

Adjacency is structurally proven rather than guessed. Of 80,445 adjacency
slots, 21,147 use the `0xFFFFFFFF` boundary sentinel. All other 59,298 slots
are in range, never self-reference or repeat within a face, are reciprocal,
and connect triangles sharing exactly two source vertices. This represents
29,649 unique connected edges.

All 80,445 vertex samples are finite, lie within the paired terrain bounds,
and can be sampled from section 1. Exactly 78,409 samples, or 97.469078%,
match the bilinear terrain height within `1e-6` source units. The aggregate
mean absolute difference is about 5.348337 units and the 95th percentile is
zero. Thirty-four maps match at every sample; `ced01` and `pfved` contain
intentional-looking elevated surfaces, including a maximum difference of
2,116 source units. The reader retains those authored heights and never
projects navigation faces onto terrain.

Twenty-five maps contain 112 trailing integer pairs. Most resemble final
face-range markers, but `vz_my` contains `(1708, 17)` despite having only 889
faces. That disproves a universal face-range interpretation. The pairs are
therefore typed and preserved while their semantics remain explicitly
unassigned.

Blender deduplicates exact source positions into one mesh, retains source face
index, flag, and all three neighbor slots as face-domain integer attributes,
and displays the object as an in-front wire overlay. The object is raised
`0.05` Blender units to avoid terrain z-fighting, while its mesh vertices
remain the direct `(x, -z, y)` conversion. It is hidden from rendering by
default. The `vz_my0` profile yields 275 faces and 253 unique vertices, with
all 825 stored vertex samples matching terrain exactly.

## Remaining map forensic inspection

The `.set`, `.earth`, and `.mete` inspection path still reports only source
identity, header candidates, alignment, and printable-run locations. No
semantics are assigned.

Further map expansion is deferred while animation and attachment work is
active. The retained map backlog includes unknown `.BSMAP` sections, exact
terrain blending, placement transforms and event/link semantics, `.NAV`
flags/tails, section-6 navigation relationships, `PROPATTR.BSATTR` runtime
meanings and orientation, `.CAM` categories/timing, and semantic
`.set`/`.earth`/`.mete` readers. See [the project roadmap](ROADMAP.md) for the
ordered list and criteria for resuming map work.

Observed level `res1` packages also contain `.BSATTR` and camera members.

## `PROPATTR.BSATTR` named prop grids

`PROPATTR.BSATTR` is byte-identical across all 36 observed maps: 136,478 bytes
with SHA-256
`d9fb9ebd5a63eae0a159ca1a34eb2b05d3a2336658692ce88cd784a31d3a2720`.
The opening `100` is a version marker rather than a record count. The exact
bounded grammar is:

```text
u32 version                         // 100
u32 record_count                    // 359

record records[record_count]:
  u32 skin_name_size
  char skin_name[skin_name_size]    // safe ASCII .SKIN name
  u32 extent[4]
  u32 unassigned_value
  u32 width
  u32 height
  u8 values[width * height]
```

All 359 case-insensitively unique names resolve to the shared
`SKINLIST.DAT`. Every record satisfies these structural identities:

```text
width  = extent[0] + extent[2] + 1
height = extent[1] + extent[3] + 1
```

The grids contain 119,847 cells. Their exact aggregate value counts are:

| Value | Count |
| ---: | ---: |
| `0` | 69,169 |
| `1` | 11,792 |
| `2` | 38,349 |
| `5` | 537 |

The fifth integer is zero in 322 records, `0xFFFFFFFF` in 14, and one of
`2`, `3`, `4`, `8`, `9`, `10`, or `12` in the other 23. It is retained in
both raw unsigned and signed forms, but no enum, flag, or runtime meaning is
assigned.

Same-named `.BM` bounds are recoverable for 354 records. For 342, or
96.610169%, the four extent values exactly equal model X/Z bounds rounded to
100-source-unit cells in the observed ordering:

```text
round(abs(min_x) / 100)
round(max_z / 100)
round(max_x / 100)
round(abs(min_z) / 100)
```

The other 12 differ by one boundary cell in one or two components, generally
where a model bound lies close to the half-cell threshold. Five records have
no same-named model in the level-package corpus. This strongly supports an
origin-centered 100-source-unit footprint relationship, but does not prove
grid row orientation, cell-center rules, collision behavior, or gameplay
meaning.

Across all maps, 69,863 of 159,450 placements (43.814989%) resolve to an
attribute record, spanning 351 of the 359 names. Per-map coverage ranges from
18.701470% to 85.143354%. Absence is represented as no record and is never
silently replaced with an all-zero grid.

The level adapter creates a packed, non-color false-color diagnostic image for
each attribute-bearing skin actually used by the selected map. The palette is
bijection-only visualization (`0` black, `1` red, `2` green, `5` magenta);
the original bytes remain in the pure codec and their SHA-256 is attached to
the image, template collection, and placements. Stored row order is retained
without assigning a world orientation. No grid value changes geometry,
placement, collision, navigation, or rendering.

## `.CAM` bounded static camera states

Each package contains three `.CAM` members, for 108 members total and 33
unique payloads. The common header begins:

```text
char magic[18]          // "GenericCamVer2.00\0"
u8 header_padding[2]    // unassigned; preserved
u32 version             // 0 for the exact empty profile, otherwise 100

// Present only for version 100:
u32 category_count[6]
u8 variable_payload[]
```

The final two bytes of the nominal 20-byte identifier field are not safe to
call NUL padding: 104 members contain `0000`, while four user members contain
`f7f0`, `f880`, or `f820`. The reader validates only the 18-byte terminated
identifier and preserves those two bytes. The shared 24-byte `DEFAULT_.CAM`
contains that header and version zero with no trailing bytes. Shared
`DEFAULT.CAM` is 14,376 bytes with counts `(1, 3, 2, 10, 11, 4)`; map/user
members range from 3,585 to 14,812 bytes and use heterogeneous category mixes.

A fixed 109-byte state signature is recoverable inside every nonempty variable
payload:

| Relative offset | Type | Bounded interpretation |
| ---: | --- | --- |
| `0x00` | `float3` | Eye position |
| `0x0C` | `float3` | Target position |
| `0x18` | `float` | FOV candidate in radians |
| `0x1C` | `u32[3]` | Small unassigned controls |
| `0x28` | `float[2]` | Finite unassigned scalar candidates |
| `0x30` | `u8[61]` | Opaque state suffix |

The scanner accepts a state only when all vector/scalar values are finite and
bounded, eye and target differ, the FOV candidate lies in `0.05..1.5` and is
quantized to `0.005` within float tolerance, and the three controls fit the
observed bounds `<= 9`, `<= 9`, and `<= 2`. Additional opaque-signature checks
require the `u32` at `+0x34` and bytes at `+0x38..+0x39` to be boolean-sized,
with `+0x3A..+0x58` all zero. These bytes remain opaque despite being used as
recognition evidence.

All 72 nonempty members pass this bounded profile. It finds 6,554 states in
4,195 contiguous runs, including 1,982 states in 631 user/map runs. The states
cover 714,386 of 758,353 nonempty payload bytes, or 94.202304%; all remaining
43,967 bytes are retained as offset-bearing opaque ranges. State bytes,
opaque suffixes, header padding, and gaps remain available to callers with
SHA-256 identities.

Every recovered eye/target pair is nondegenerate. FOV candidates range from
approximately `0.1` to `1.265` radians and follow the exact `0.005`
quantization. Across 2,359 adjacent states with no intervening gap, median eye
movement is about 155.77 source units, median target movement is about 46.46,
and median look-direction cosine is about 0.989208. This supports static
eye/target/lens-like preview semantics without proving category membership or
timing. The two scalars at `+0x28` and `+0x2C` sometimes resemble near/far
values, but negative, zero, and reversed pairs disprove assigning that meaning
universally.

The Blender adapter imports `USER_*.CAM` members by default; shared/default
members are opt-in. Eye and target use `(x, -z, y)` plus the selected scale.
Each camera's local `-Z` points at its target, and the recovered FOV candidate
is applied only as a preview angle with an explicitly unverified
horizontal/vertical axis. No Action, keyframe timing, category meaning, clip
distance, or opaque control is invented. State/run offsets, controls,
state/suffix hashes, source identity, limitations, and a hashed manifest of
opaque gaps persist as custom properties.

This is still a bounded signature scanner, not a complete grammar for the six
variable record categories. Opaque gaps between state runs can contain other
records and remain unapplied.

## Writer and handoff gates

There is no native writer or export operator. A writer profile must remain
disabled until unedited parse/serialize output is byte-identical across the
profile's complete private corpus. Edited output must then reparse, preserve or
explicitly reject every unknown range, pass mod validation and staging, and
survive isolated in-game comparison.

Future replacement payloads belong only under `mods/<id>/files/data/`. The
versioned `n3-blender-export.json` receipt belongs beside `mod.toml`, not under
`files/`, and the current recomp stager does not consume it. The authoritative
contract is the recomp repository's
`docs/schemas/n3-blender-export-v1.schema.json`; it is intentionally not
duplicated here while no exporter exists.

## Current unknowns

- Meanings of unlabelled header fields, compact-record fields, material tail
  flags, stream trailers, and optional `.bm` record trailers.
- `.skin` secondary material structures, unresolved lookup rules, shader
  semantics, cubemap presentation, and effect-specific behavior.
- Meanings of character `.ba` fixed-field padding, unassigned bind-metadata
  floats, mode `2`, original clip names, source frame rate, duplicate-frame
  key semantics, trailing payload profiles, and interpolation details beyond
  the preview; storage and clip linkage of AniTool signal records.
- Package compression/writer determinism and the alternate
  `portrait_cache.pak` profile.
- Runtime meanings of parsed `.BSMAP` section-2/3 vertex values and
  section-6/19 fine-grid values; meanings of sections 4, 7-14, and 18; and
  section 17 beyond its positional cross-check, including collision and other
  terrain relationships.
- Exact section-5 yaw/scale encoding, parent/link behavior, special-Y
  semantics, spatial-index quantization, and opaque trailing-event grammar.
- Exact `.BSMAP` runtime blend interpolation, detail-texture UV scale, and the
  alpha-channel roles of the five DXT3 detail textures.
- Runtime meanings of the `.NAV` face flag and trailing integer-pair table.
- Semantic layouts for the opaque `SKINLIST.DAT` metadata bytes,
  runtime meanings and orientation of `PROPATTR.BSATTR` values, its
  unassigned per-record integer, the six variable camera record categories
  and their timing, the two unassigned camera scalar candidates, `.set`,
  `.earth`, and `.mete` members.
- Native writer invariants and runtime validation requirements.
