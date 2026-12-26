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

Compact records do not contain the transform range. The importer does not apply
this matrix; it is kept on each object as `n3.record.source_transform`. Of
1,383 distinct retail models, 631 have a non-identity matrix. For 609 of those
the stored model bounds fit only the untransformed vertices, and for none only
the transformed ones. The packed `.BSATTR` collision extents agree: in the 621
records where the two readings differ, all fit the untransformed vertices to
within one cell. Applying the matrix scaled some props by more than 50 and laid
some characters on their backs. Its purpose is unknown. Every header is followed by two length-prefixed, NUL-terminated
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
array, and a fixed-size state block: 136 bytes in version `0x1004` and 20 bytes
in version `0x1003`. The next pass starts directly after that block, and
`FF FF FF FF` follows the last one.

Some package files continue past that marker, or hold readable names inside a
state block. These bytes look like leftovers from an earlier, longer save: they
can repeat whole passes, name textures the game does not ship, or decode as
non-finite floats. The reader therefore takes exactly the declared number of
passes from the front of the file and never treats later bytes as passes.
Of 1,610 distinct `.skin` payloads in the owned corpus, 1,597 parse. The other
13 are 12 water surfaces and one earth effect with parameters outside the
recognized families; no level places them.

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
of their containing primary passes, where a tail is every byte up to the next
pass or the end of the file. Two effect and five texture references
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
2,033 `.bm`, 809 `.bin`, and 685 `.ba` members. Every descriptor passes the
strict `.skin` profile, giving 3,122 deterministic descriptor/model candidates.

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

The complete 0.14.0 read-profile scan measured these separate populations:

| Animation population | Accepted | Trailing data | Inverse-bind profile | Unclassified | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Unique payloads | 49 | 11 | 7 | 0 | 67 |
| Member occurrences | 565 | 57 | 63 | 0 | 685 |

Fixed-field padding is counted only for accepted animations. Tail bytes are
the bytes after the first NUL, including zero and nonzero bytes; their contents
are not published.

| Accepted animation population | Field | Fields | Tail bytes | Fields with nonzero tail | Nonzero tail bytes |
| --- | --- | ---: | ---: | ---: | ---: |
| Unique payloads | Bone name | 3,109 | 749,373 | 1,747 | 194,837 |
| Unique payloads | Parent name | 3,109 | 754,486 | 1,779 | 187,800 |
| Member occurrences | Bone name | 31,817 | 7,668,786 | 17,986 | 1,987,450 |
| Member occurrences | Parent name | 31,817 | 7,718,690 | 18,198 | 1,913,366 |

The aggregate-only baseline is `docs\snapshots\character-animation-0.14.2.json`.
Its `n3.character-corpus-snapshot` envelope is schema version `1`, has
`complete: true`, and has SHA-256
`a86c062c0c437a66048ec910c5590abfbccbe846192d84d1d23f2f964ad55fa5`.
The `0.14.2` in its filename names the read profile the snapshot was made with.
The older `character-animation-0.14.0.json` is kept as history. It differs only
through two descriptors that its reader refused, one in a character package and
one in the weapon package; the current reader accepts both.
From the source checkout, reproduce the local comparison:

```powershell
python -B tools\character_corpus_report.py '<owned-packed-resource-root>' --check docs\snapshots\character-animation-0.14.2.json
```

Two independent runs returned `match`, no changes, and identical 103-byte
JSON with SHA-256
`3b0a36d794e247105482c80952a14a90626630af5b6d6ad23b338f1d2999c02b`.
The original `0.14.0` comparison used recomp commit
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`, which is not a release pin.
The report tool and snapshot are source-checkout files and
are not shipped in the extension ZIP. Remaining release gates are tracked in
the [roadmap](ROADMAP.md#continuous-integration-and-release).
This character and attachment inventory is not a complete release, writer,
staging, visual, or in-game gate.

Animation linkage is filename-derived but now recorded explicitly on every
candidate:

1. replace the exact resolved `.bm` suffix with `.BA`;
2. only if that is missing and the model stem ends in digits, remove all
   trailing digits and try `.BA` again;
3. reject an ambiguous case-insensitive result without trying to bypass it.

Across the 3,122 candidates, 174 resolve by exact model stem, 150 by the
numeric-suffix fallback, and 2,798 have no linked animation. These 324 links
target 246 distinct package members. Twenty-six members are shared by multiple
model variants: 12 have two links, two have four links, and 12 have six links.
The other 439 `.ba` members are not linked by a parsed descriptor/model
candidate and remain package inventory rather than silently assigned.

All 324 linked candidates have their required texture dependencies. The
current complete marker-2 model, weights, palette, and strict-animation gate
accepts 105 candidates: 62 exact links and 43 numeric-suffix links. The other
219 fail explicitly in model parsing/classification (115 unsupported model
headers, 62 marker-1 models, 21 unsupported mesh records, and 21 weight streams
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
Representative selection picks, for idle, the least motion per frame among
20-180-frame clips that animate at least four body bones; for locomotion, the
most leg motion among 15-120-frame clips, discounted by loop error; and for
action, the most motion among the remaining action-length clips. It needs at
least three clips and a match for each role; otherwise the first three source
clips are imported under neutral names, with a warning. For `C_LP_KF1`, these are clips 2, 33, and 13.
Neither naming mode claims original game-state semantics.

The recovered transforms use row-vector matrices with translation in the final
row. Stored quaternions are XYZW; their normalized rotation matrices are
transposed to the source row-vector convention. Blender Action generation
converts each complete source global pose. Source bones run along their local
+X axis and Blender bones along +Y, so rest matrices are post-multiplied by a
fixed axis permutation and imported bones keep their source direction.
Consecutive quaternion keys are kept on the same sign. Blender's actual edit-bone rest
matrix is not assumed to equal the converted source bind matrix: each pose is
rebased as `source_pose * inverse(source_rest) * blender_rest` before Blender's
parent-aware rest/pose conversion derives the local pose basis. This preserves
the source deformation transform even when Blender canonicalizes a bone's
display axis or roll. Nonidentity quaternion, bind-basis, and two-bone
hierarchical regressions guard these conversion steps. Measured residuals are
in the [roadmap](ROADMAP.md#private-blender-preview-comparison).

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

### Structured character rejection diagnostics

`N3FormatError` remains a `ValueError` with unchanged arguments and message. Its
optional `code` is a stable string or `None`; callers must not infer a code
from the message. The currently assigned codes are:

| Code | Exact rejection |
| --- | --- |
| `ba-trailing-data` | The strict character `.ba` reader traversed all declared tracks but found bytes remaining after them. |
| `ba-inverse-bind-profile` | A finite inverse-bind matrix fails the current affine, normalized-rotation, or orthogonal-rotation profile. Non-finite matrices are not classified as this profile. |
| `bm-unsupported-header` | The `.bm` header size or its signature, field count, marker, or reserved field is outside the supported header profiles. A truncated header is not classified as this code. |
| `bm-invalid-mesh-record` | A mesh record at the expected offset fails the bounded record-header, name, or material-extent check. Other record and stream failures, including failure to locate a subsequent record, are not automatically assigned this code. |
| `bm-weights-without-bone-indices` | A marker-2 mesh record has a weight stream but no recognized bone-index stream. Other influence and weight errors remain distinct. |
| `character-non-marker-2` | The complete character candidate loader parsed a model whose marker is not `2`; the current `.bm` reader accepts only markers `1` and `2`. |
| `skin-parse` | The detailed character inventory classified an `N3FormatError` while parsing a `.skin` descriptor. This is an inventory outcome code, not a claim that `parse_skin()` itself assigned the code. |

Other `N3FormatError` instances remain unclassified (`code is None`) unless a
specific rejection site assigns a code. The optional code does not establish a
new supported format or relax the existing profile gates.

`n3_blender.character.inventory_character_package_detailed()` returns a
`CharacterInventory` with sorted `candidates` and one `outcomes` entry per
`.skin` member in resource package order. Each outcome retains the
`skin_entry`, including its index, so duplicate member names remain
distinguishable. Its `status` is `candidate`,
`skin-parse`, `model-unresolved`, `model-not-bm`, `model-lookup-error`, or
`dependency-lookup-error`. For unresolved models, `model_reference`,
`model_lookup_status` (`missing` or `ambiguous`), and `model_matches` preserve
the lookup result. Parse and lookup failures retain `error_message` and the
optional `error_code`; `skin-parse` also retains any underlying parser code
as `source_error_code`. Uncoded lookup errors stay uncoded. Other exception
types propagate. A `candidate` can still have missing or ambiguous
dependencies, which remain on the candidate rather than being treated as a
successful complete load.

The existing `inventory_character_package()` returns the same candidate tuple
as before, ordered by dependency completeness, case-folded name, then
descriptor entry index. It continues to propagate lookup exceptions that were
not previously skipped. `load_character_candidate(package_pair, candidate)`
exposes the existing complete model, influence, animation, palette, and texture
gate for one candidate; inventory alone does not run that gate.

### Aggregate character corpus-report contract

`n3_blender.corpus_report` and `tools/character_corpus_report.py` are
standard-library, `bpy`-independent, read-only tools. Members are inspected in
memory and never extracted. Output contains aggregate counts, fixed profile and
diagnostic identifiers, and SHA-256 multiset fingerprints; it contains no
retail bytes, raw exception messages, package/member/bone names, or absolute
host paths. The `0.14.0` character-animation snapshot above records the
reviewed aggregate baseline, not a complete release gate.

On Windows, for example:

```powershell
python tools\character_corpus_report.py '<owned-packed-resource-root>'
python tools\character_corpus_report.py '<owned-packed-resource-root>' --snapshot
python tools\character_corpus_report.py '<owned-packed-resource-root>' --compare '<snapshot-file>'
python tools\character_corpus_report.py '<owned-packed-resource-root>' --attachment-pair 'relative\resource.pak' 'relative\texture.pak'
```

The first command writes an `n3.character-corpus-report`, version `1`, to
stdout. `--snapshot` instead writes a version-`1`
`n3.character-corpus-snapshot` envelope containing the complete report; it
does not write a file itself. `--compare` (or its `--check` alias) reads such a
snapshot and writes an `n3.character-corpus-comparison`, version `1`, with
`match` or `drift` and a
sorted field-level `changes` list. All normal and error stdout is JSON; help
and diagnostics are on stderr. CLI JSON uses ASCII with LF line endings for
byte-reproducible output. Exit codes are `0` for success or a match, `1`
for validated drift, and `2` for invalid input, incomplete discovery/reading,
or an unclassified error. An incomplete scan emits its incomplete report,
not a success-shaped snapshot or comparison. Missing animation or texture
dependencies and known unsupported profiles are *classified outcomes*, not
automatically an incomplete scan.

Discovery recursively pairs case-insensitive `*_char_res.pak` and
`*_char_tex.pak` names **in the same directory**, without basename fallback
across directories. Both orphan roles and duplicate case-folded siblings are
counted. No character pairs, an orphan or ambiguous family, an unreadable or
unsupported package, an inaccessible directory, a skipped symbolic
link/reparse point, or an invalid explicit selection makes the report
incomplete. The selected root and its ancestors, scanned directories, and
selected files are checked for links/reparse points; file identity is checked
around opening. PAK reader size and member bounds remain in force. The
discovery deliberately does not follow links or extract an archive.

For bounded attachment *inventory only*, discovery also looks for the known
`res_weapons.pak` / `tex_weapons.pak` pair and the literal
`res_accessories.pak` / `tex_accessories.pak` and
`res_accessory.pak` / `tex_accessory.pak` name candidates. These are selection
hints, not evidence that an asset belongs to a character or bone. An explicit
`--attachment-pair` can select other resource/texture archives beneath the
root, with relative arguments interpreted from that root. Identical repeated
selections are deduplicated; conflicting file reuse is invalid. The detailed
descriptor inventory records attachment outcomes, while the existing static
inventory supplies issue-stage, unpaired-model, opaque-member, and dependency
counts. The static inventory can retain a candidate after a texture-lookup
issue that the detailed inventory rejects; these are intentionally separate
counts. No attachment load gate, socket, local transform, or relationship is
inferred.

The report's counted populations are intentionally distinct:

- `character.descriptors.rows` is a sorted, multiplicity-compressed table
  covering **every** `.skin` occurrence in each successfully read pair.
  Status, model lookup, stable diagnostic, animation linkage, missing
  required/optional texture flags, ambiguous texture flag, and complete-load
  gate outcome are recorded together. Duplicate descriptors remain multiple
  occurrences even if their names or payload hashes coincide. Fixed status,
  linkage, rejection, and error buckets are present even when zero.
- Candidates use the existing exact-then-numeric animation lookup, including
  separately counted ambiguous exact and ambiguous numeric results. Texture
  reference counts preserve repeated references; `resolved_texture_members`
  counts distinct member occurrences per candidate. An absent optional
  cubemap does not block the gate, but any ambiguous texture, including an
  optional cubemap, does. Only dependency-complete candidates are passed to
  `load_character_candidate`; `not-attempted` is not a strict-gate rejection.
- Every `.ba` member occurrence is parsed through `n3.ba.character-v1`,
  including members not linked by a candidate. `occurrence_profile` counts
  all members; `unique_profile` and `accepted_unique_stats` count each
  distinct payload hash once. `accepted_occurrence_stats` weights the same
  structural statistics by member occurrences. Known trailing-data and
  inverse-bind rejections have fixed buckets; any other error is
  `unclassified` and prevents a successful gate. `bone_clip_profiles` groups
  accepted unique payloads and occurrences by their exact bone/clip counts.
- A **shared member** is one package member occurrence targeted by more than
  one parsed descriptor/model candidate. An **inventory-unreferenced member**
  is targeted by none of those candidates, not a claim that the game never
  uses it. Link-count buckets distinguish `0`, `1`, `2`, `3-4`, and `5+`;
  `member_link_multiplicity` also records the exact sorted link-count
  distribution.
  The referenced and unreferenced *unique-payload* populations can overlap
  when the same bytes occur in multiple members; the exclusively unreferenced
  count removes that overlap.
- Animation statistics count bones, clips, source-frame slots, per-bone tracks,
  translation/rotation/scale keys, consecutive repeated-frame keys and affected
  tracks, root-channel keys, hierarchy edges and depth buckets. A repeated key
  is each extra adjacent key with the same frame. Fixed name/parent padding
  counts fields, all bytes following the first NUL, fields with nonzero tail
  bytes, and those nonzero bytes; padding contents are never emitted. Model
  statistics count candidate occurrences separately from accepted unique model
  payloads, with mesh records, vertices, palette entries actually used by
  positive weights, influence arities, and zero/nonzero weights. Candidate
  deformation counts weighted and unweighted animation bones and root bones,
  without labeling unweighted bones as sockets or helpers.
- Character `.bin` companions retain only member/unique-hash counts, total
  sizes, bounded printable-run counts and maximum length, alignment counts,
  and a fingerprint. Printable text, header words, decoded chunks, and signal
  semantics are not exported.

All fingerprints are SHA-256 of a domain-separated multiset: start with ASCII
`n3.character-corpus.multiset-v1` followed by NUL, serialize each record as
ASCII JSON with sorted keys and compact separators, sort those byte strings,
then append each as an eight-byte big-endian length and its bytes. Duplicate
records are appended repeatedly. Pair records contain the resource and
texture archive hashes; model, animation, companion, and attachment-member
records additionally contain their payload hash and fixed category or link
count as applicable. Descriptor records contain the pair and descriptor
hashes, sorted matched-model and resolved-texture hashes, the fixed outcome
tuple, sanitized source diagnostic, and linked animation hash or null.
Candidate fingerprints use the candidate subset of those records. Names and
paths are never serialized into a report. Archive hashes are intentionally
part of the fingerprint, so changed archive bytes or member ordering are
visible even when aggregate counts happen to agree.

`validate_report()` and `validate_snapshot()` enforce the exact versioned
shape, fixed buckets and safe identifier vocabulary, sorted unique rows,
nonnegative integer types, hash syntax, completeness, and cross-section sum
invariants. They check, among other things, pair and descriptor accounting,
candidate/dependency/gate totals, member versus unique profile counts,
referenced/shared/unreferenced linkage, hierarchy and padding totals, and
palette/weight arities. Versioned reader-profile identifiers with the same
known prefixes remain valid comparison values so a profile change is drift
rather than silently normalized. Unknown fields, malformed or duplicate JSON
keys, unsupported schema versions, and incomplete snapshots are rejected.
Only validated scalar fields and fixed schema paths enter a comparison; an
untrusted snapshot cannot inject arbitrary field names, package names, paths,
or exception text into the diff. The snapshot reader is bounded to 32 MiB of
UTF-8 JSON.

### Synthetic corpus-report coverage matrix

The following matrix describes redistributable synthetic fixtures and injected
failures, not private-corpus or in-game evidence. `C.` abbreviates
`tests.test_corpus_report.CorpusReportTests.test_`; `A.`, `M.`, and `H.`
abbreviate the corresponding `test_` methods in
`tests.test_animation.AnimationCompanionTests`, `tests.test_model.ModelTests`,
and `tests.test_character.CharacterInventoryTests`. Tests create only local
synthetic snapshots and remove their fixture directories; they do not create a
private snapshot.

| Rejection or descriptor outcome | Synthetic assertion | Test methods |
| --- | --- | --- |
| Fixed version-1 vocabulary | All descriptor, lookup, linkage, gate, animation, pair-failure, member, and unclassified-error buckets, including zero buckets, retain their exact identifiers. | `C.v1_fixed_rejection_and_descriptor_vocabulary` |
| `ba-trailing-data` | A gate row and both BA profiles classify trailing bytes, including zero bytes; duplicate rejected payloads count separately by occurrence. | `C.candidate_gate_preserves_each_stable_rejection_and_zero_bucket`, `C.rejected_animation_payloads_count_occurrences_and_unique_hashes`, `A.codes_unexplained_character_animation_trailing_data` |
| `ba-inverse-bind-profile` | Finite non-affine, non-normalized, and non-orthogonal matrices receive the code in both BA populations; rejected BA multiplicities are retained. | `C.inverse_bind_variants_are_classified_in_both_ba_profiles`, `C.candidate_gate_preserves_each_stable_rejection_and_zero_bucket`, `A.codes_each_unsupported_inverse_bind_profile` |
| `bm-unsupported-header` | Header size, signature, field count, marker, and reserved-field variants are coded and attributed to the candidate gate; a truncated header is not assigned that code. | `C.model_header_and_record_rejection_boundaries_in_gate`, `M.codes_unsupported_model_headers`, `M.truncated_model_header_is_unclassified` |
| `bm-invalid-mesh-record` | Invalid expected record headers, root/mesh names, material counts, and material extents are coded; an unrelated invalid mesh index is not mislabeled as that code. | `C.model_header_and_record_rejection_boundaries_in_gate`, `C.candidate_gate_preserves_each_stable_rejection_and_zero_bucket`, `C.real_nonfinite_ba_and_invalid_model_remain_unclassified`, `M.rejects_out_of_range_index` |
| `bm-weights-without-bone-indices` | A weight stream without recognized indices is attributed to the gate and its stable bucket. | `C.candidate_gate_preserves_each_stable_rejection_and_zero_bucket`, `M.codes_weights_without_bone_indices` |
| `character-non-marker-2` | A model parsed under marker 1 is rejected by the character gate, not the general model reader. | `C.candidate_gate_preserves_each_stable_rejection_and_zero_bucket`, `H.codes_non_marker_2_character_and_preserves_selection_behavior` |
| `skin-parse` | Truncated and unsupported-version descriptors are counted, with `not-attempted` model lookup, the fixed diagnostic, and no candidate gate. | `C.truncated_and_unsupported_descriptors_are_known_skin_parse_outcomes`, `C.descriptor_failure_rows_preserve_status_lookup_and_diagnostic`, `H.detailed_inventory_records_every_descriptor_in_source_order` |
| `model-unresolved` | Missing and ambiguous model references remain distinct descriptor rows and are not candidates. | `C.descriptor_failure_rows_preserve_status_lookup_and_diagnostic` |
| `model-not-bm` | An injected resolved lookup to a non-BM member retains the resolved status without manufacturing a candidate. | `C.descriptor_failure_rows_preserve_status_lookup_and_diagnostic`, `C.resolved_non_model_descriptor_outcome_is_not_discarded` |
| `model-lookup-error` | Injected known and unknown diagnostic codes preserve the error row; unknown codes become unclassified without exposing their text. | `C.descriptor_failure_rows_preserve_status_lookup_and_diagnostic`, `C.unclassified_animation_gate_and_lookup_errors_do_not_leak` |
| `dependency-lookup-error` | Texture and animation lookup errors retain the descriptor outcome; unrelated candidates survive and the failed candidate's BA is unreferenced. | `C.dependency_lookup_error_preserves_other_descriptor_outcomes`, `C.animation_lookup_error_leaves_the_existing_member_unreferenced` |
| Descriptor source diagnostic | Unknown source codes and messages are sanitized before fingerprinting; known, unknown, and absent source codes remain distinguishable as documented. | `C.descriptor_source_diagnostics_are_sanitized_before_fingerprinting` |
| Unclassified BA and gate failures | Non-finite BA matrices and invalid model indices, uncoded/unknown `N3FormatError`s, and unexpected exceptions stay unclassified; they make the report incomplete rather than impersonating stable codes. | `C.real_nonfinite_ba_and_invalid_model_remain_unclassified`, `C.unclassified_animation_failures_are_cached_but_counted_per_member`, `C.candidate_gate_cache_preserves_classification_per_descriptor` |

| Population, lookup, or discovery case | Synthetic assertion | Test methods |
| --- | --- | --- |
| Exact animation linkage | Exact model-stem BA wins even when a numeric-stripped alternative exists. | `C.exact_lookup_precedes_numeric_and_ambiguity_stops_fallback` |
| Numeric-stripped linkage | A missing exact BA falls back to the numeric-stripped model stem. | `C.exact_lookup_precedes_numeric_and_ambiguity_stops_fallback`, `H.records_numeric_suffix_animation_fallback` |
| Missing animation | Neither lookup resolves; the candidate remains incomplete and its gate is not attempted. | `C.exact_lookup_precedes_numeric_and_ambiguity_stops_fallback` |
| Ambiguous exact animation | Duplicate case-folded exact names are counted separately from numeric ambiguity and prevent fallback. | `C.exact_lookup_precedes_numeric_and_ambiguity_stops_fallback`, `H.rejects_ambiguous_animation_without_using_fallback` |
| Ambiguous numeric animation | Duplicate numeric-stripped BA names produce the numeric ambiguity bucket and no gate attempt. | `C.exact_lookup_precedes_numeric_and_ambiguity_stops_fallback` |
| Occurrences versus unique payloads | Accepted and rejected duplicate BA hashes, distinct rejected hashes, model candidates, and equal payloads in different package pairs retain their respective occurrence and unique populations. | `C.rejected_animation_payloads_count_occurrences_and_unique_hashes`, `C.equal_payloads_in_different_pairs_are_distinct_members`, `C.exact_bone_clip_profiles_cover_all_accepted_members` |
| Shared and inventory-unreferenced BA | Exact multiplicities `0`, `1`, `2`, `3`, `4`, `5`, and `7` exercise every bucket; BA members without candidates, including failed/missing descriptors, remain inventory-unreferenced. | `C.link_multiplicity_includes_shared_and_inventory_unreferenced_members` |
| Referenced/unreferenced unique overlap | Identical bytes in linked and unlinked members belong to both populations but not the exclusively-unreferenced population. | `C.link_multiplicity_includes_shared_and_inventory_unreferenced_members`, `C.animation_lookup_error_leaves_the_existing_member_unreferenced` |
| Texture dependencies | Repeated references, required and optional missing textures, and required/optional ambiguity are counted independently; optional missing is nonblocking, ambiguity is blocking. | `C.occurrences_linkage_rejections_and_aggregate_statistics`, `C.dependency_reference_occurrences_and_all_key_channels` |
| Repeated frames and padding | Multiple adjacent repeated keys across all channels, bones, and clips count extra keys and affected tracks; fixed-field tails count zero/nonzero bytes and fields without exposing padding. Unique statistics and occurrence-weighted statistics are checked separately. | `C.repeated_frame_runs_and_padding_are_weighted_by_member_occurrence`, `C.dependency_reference_occurrences_and_all_key_channels` |
| Model/deformation statistics | Positive versus zero weights, palette use, influence arity, weighted and unweighted bones and roots are aggregate counts, not socket claims. | `C.weight_and_palette_counts_use_positive_weights`, `C.unweighted_root_and_unused_palette_entries_are_counted`, `C.occurrences_linkage_rejections_and_aggregate_statistics` |
| Orphan character archives | Missing resource and texture halves, including identical stems in different directories, do not pair. | `C.incomplete_pairs_and_bad_archives_are_reported`, `C.character_orphans_with_same_stem_in_different_directories_do_not_pair` |
| Orphan attachment archives | Weapon and both accessory naming forms are counted by family and directory; both orphan roles make the scan incomplete. | `C.orphan_attachment_families_do_not_pair_across_directories` |
| Ambiguous archives | Case-folded duplicates in each resource/texture role and both sections count as ambiguous and remain unpaired. Mocked directory entries simulate case-colliding siblings on Windows. | `C.casefold_ambiguity_counts_both_archive_roles_in_each_section`, `C.case_insensitive_siblings_and_ambiguous_archives` |
| Package failure matrix | Actual malformed synthetic PAKs plus injected I/O and unexpected exceptions cover resource and texture roles in both sections; detailed and static inventory failures are also counted. | `C.pair_failure_matrix_covers_both_roles_and_sections` |
| Explicit pairs and unsafe discovery | Duplicate selections deduplicate; conflicts, reserved-file reuse, traversal/outside selection, links, and scan errors make discovery incomplete. | `C.explicit_pair_deduplication_and_invalid_reuse`, `C.conflicting_explicit_pairs_are_order_independent`, `C.links_and_outside_explicit_selections_are_not_followed`, `C.inaccessible_scan_is_counted_without_exception_text` |
| Attachment and companion errors | Injected companion, attachment-descriptor, and static-inventory failures increment their respective unclassified buckets; a static candidate can coexist with a detailed texture-lookup failure. | `C.unclassified_companion_attachment_descriptor_and_inventory_errors`, `C.attachment_inventories_and_opaque_companions_are_bounded` |
| Deterministic ordering | Directory creation order, explicit selection order, repeated CLI output, sorted compressed rows, BA shape rows, and link multiplicities are stable. Reordered archive members keep aggregate rows but deliberately change fingerprints. | `C.determinism_is_independent_of_directory_creation_order`, `C.conflicting_explicit_pairs_are_order_independent`, `C.member_order_changes_fingerprints_not_sorted_aggregate_rows` |
| Fingerprint construction | An independently constructed domain-separated, length-delimited canonical multiset hash verifies ASCII escaping, ordering, and duplicate sensitivity. | `C.multiset_fingerprint_uses_canonical_length_delimited_records` |

| Schema, snapshot, or privacy case | Synthetic assertion | Test methods |
| --- | --- | --- |
| Schema shape and scalar bounds | Unknown/missing fields and buckets, wrong schema/version, invalid identifiers or hashes, booleans/floats/negative/oversized counts, and oversized/non-list rows are rejected. | `C.schema_invariant_matrix_rejects_inconsistent_synthetic_reports`, `C.schema_validation_rejects_malformed_and_inconsistent_data` |
| Row invariants | Invalid row shape, vocabulary, counts, flags, gate/status combinations, duplicate rows, and unsorted rows are rejected. | `C.schema_invariant_matrix_rejects_inconsistent_synthetic_reports` |
| Cross-section invariants | Pair and selection accounting; descriptor, dependency and gate totals; animation profiles, links, hierarchy, repetition, padding and occurrence weighting; model weights, palettes and deformation; attachment and error totals are checked by 71 named mutations. Each is rejected as a report, snapshot, and comparison input. | `C.schema_invariant_matrix_rejects_inconsistent_synthetic_reports` |
| Snapshot input | Duplicate JSON keys at root and nested levels, malformed/non-UTF-8 JSON, non-finite constants, bad envelope/version, and a patched small size limit are rejected. | `C.snapshot_reader_rejects_malformed_duplicate_and_oversized_json` |
| Incomplete report | A valid but incomplete report cannot be snapshotted or compared; CLI snapshot/compare requests emit the incomplete report with exit `2`. | `C.incomplete_report_cannot_be_snapshotted_or_compared` |
| Snapshot drift | Profile changes, same-aggregate changed payloads, added/removed list rows, and added duplicate BA occurrences produce sorted field-level drift without inflating unique-payload counts; snapshots are independent copies. | `C.snapshots_are_independent_and_profile_changes_are_drift`, `C.snapshot_drift_detects_changed_payload_with_identical_aggregates`, `C.snapshot_drift_records_added_and_removed_list_fields`, `C.snapshot_drift_distinguishes_ba_occurrences_from_unique_payloads` |
| Both output streams | Synthetic sensitive paths, package/member/bone names, opaque bytes, padding, invalid arguments/snapshots, and injected exception messages never occur in either stdout or stderr across success/help, match, drift, incomplete, invalid, and unexpected-error exits. | `C.cli_redacts_both_streams_for_every_exit_kind_and_exception`, `C.cli_snapshot_match_drift_and_sanitized_invalid_snapshot` |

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

**Observed, bounded source and static trace:** an all-package scan covers 522
packages and confirms that the 11 unsupported `.ba` tails occur 57 times.
Separately, 85 unique AS-101 payloads contain 4,300 groups and 18,477 retained
records; 85 INFO-100 payloads contain 4,300 rows. For 18,474 AS records, the
word count equals the same-number signal-schema slot count; the other three
are kind 95, outside that vocabulary. The AS record words remain opaque:
matching lengths do not prove parameter values or effects. Generated code
statically connects character-table fields to BA/AS/INFO loaders and, on one
actor path, uses the installed row for INFO, BA and AS. This is conditional
wiring, not a runtime-resolved member or clip identity.

**Observed, pure-Python codecs:** `n3_blender.signals` provides the big-endian
`n3.as.101-ordered-contiguous-v1` and
`n3.info.100-fixed-rows-opaque-suffix-v1` read profiles without `bpy`. AS
groups retain ordered contiguous record offsets, record kind, time-like and
bounded words, opaque parameter words/tails, source offsets and hashes;
empty groups and the `0x10000` sentinel remain distinct. INFO preserves
86-byte rows and an opaque suffix. Header/footer/unknown ranges and the
original source bytes are retained in memory, not serialized to a new asset.
Limits include 16 MiB per source, 2,048 AS groups or INFO rows, 65,535 AS
records, and 262,144 parameter words. Synthetic malformed, bounds,
allocation-budget, and preservation tests exercise these profiles. The
filtered/known-kind labels describe bounded loader/schema observations,
not dispatch, parameter interpretation, linkage, or a writer.

**Candidate, not runtime linkage:** same-family name matching and equal
counts produce 640 occurrences for 86 candidate BA/AS/INFO triples. Their
same-index AS records number 18,618: 18,528 below the candidate BA frame
count, three equal and 87 above. The 90 exceptions disprove a universal
in-range assumption for these heuristic pairings; no individual pairing is
proved by this comparison. The deterministic full-corpus signal report
reproduced as 8,531 bytes, SHA-256
`bc6d91dab16063a1a826ad001a318c2019377077750f4d5d1935bc97782590a7`.
The recomp's
[NATIVE-CODE.md](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp/blob/main/docs/NATIVE-CODE.md) records the tail extents, source
fingerprints, static call sites, and reproduction command.

**Observed, later bounded signal probes:** Original and 30-target
actor-scoped routes each posted zero input pairs because the process did not
own the foreground. Each saw one resolver/codec-matched BA load, but zero AS
or INFO loads, typed selections, dispatches, independent effects, structural
chains and recorded losses. The matched decompressed archive content has
SHA-256 `998476909ae77902c582f5f7001aaccaa355a2dcaf08f42ee51dbc70c5cb465b`,
generation 1, slot 0, member 205, and BA SHA-256
`5133b115846a1395f6e26a6f3a78c24ac43f490048fbc325074f86ad04f6763f`;
that identifies the observed resource, not an actor or a linked clip.
The later signal inventory scanned 523 archives, parsed 521 and rejected
two; it parsed 85 AS and 85 INFO payloads, with 157 payloads repeated across
distinct archives and five repeated archive-content identities. This scope
is not identical to the earlier 522-package scan and cannot prove uniqueness.

| Route | Capture SHA-256 | Route SHA-256 | Sanitized report SHA-256 |
| --- | --- | --- | --- |
| Original | `929467ce173dc5fd65400e33d1693879e3fd2e5aefa056323375726a00b445a1` | `b7f022b1c11971e07a6bcb59f9c0ec3005fd44d50b874c535bdf1d682af3d9be` | `e52406dddb7898de3ce4a9ba11c7dbdb0dd2677f85c91c71b1ccb234ea9d19ed` |
| 30 target | `f343a64a0ccbb84ec79188fc028315231691ffa19ae0d7c0ff3f605a91c65cce` | `9063aa6ced3cee890c3c2c66a5ec49df02986a00579f89761725308a6c38340b` | `2239e6e89f4eb0754ee5f396e3f254c156265daf69d098a14581f56d2fdfb09b` |

These old v4 routes omit capture-time binary provenance. Both readers accept
them as `unverified_historical_v4_route`; historical v3 routes are
`unverified_legacy_route`. Both validate provenance when present on v4; the
recomp compares its hashes with inspected binaries, while the add-on reports
recorded-only provenance without host paths. Neither establishes which binaries
were actually loaded. Signal/quaternion losses and actor-generation mismatches
gate correlation eligibility in both readers. Prior report binary hashes were
caller supplied; sibling route/capture paths are not a cryptographic pairing.
Zero events in these uncontrolled routes do not prove the absence of signals.
The next controlled experiment needs owned foreground, two independently
identified characters, resolver-matched BA/AS/INFO, typed selection, selected
clip, dispatch and an independently observed effect, with a no-action control
and separately calibrated simulation time and actor lifetime.

An opt-in route can be started from the recomp checkout with a new run ID and
a verified diagnostic executable beneath that checkout's ignored `private`
directory:

```powershell
pwsh -NoProfile -File tools\animation_trace_run.ps1 -RunId unique-signal-30 `
  -Seconds 120 -FrameRate 30 -Scope actor -Clip all -ActivateWindow `
  -SignalProbe -AudioBackend dummy -Executable '<private-diagnostic-executable>'
```

From the add-on checkout, reduce the corresponding ignored trace and route
against the owned corpus. The trace must be in the route's `user` child;
choose a new relative report path beneath the add-on checkout, outside the
extraction and `out/game/`:

```powershell
New-Item -ItemType Directory -Path dist -Force | Out-Null
python -B tools\signal_runtime_analysis.py --capture '<ignored-v3-trace>' `
  --route '<ignored-v4-route>' --archive-root '<owned-packed-resource-root>' `
  --output 'dist\signal-aggregate-unique.json'
```

These are future experiment commands, not evidence that a fresh capture meets
the live actor, ABI, identity or effect gate. Record loss counters, input
ownership and capture-time binary provenance before interpreting any zero event
count. The output must not already exist and must remain local.

There is not yet evidence for a runtime-bound per-clip signal record:

- the selected 162-clip `.ba` consumes every byte as skeleton and transform
  tracks;
- its two fixed strings are bone and parent names, not event labels;
- character packages expose only `.skin`, `.bm`, `.bin`, and `.ba` member
  families, and no event-named companion extension;
- 11 unique `.ba` payloads have trailing bytes, but their contents are not
  decoded or linked to AS records, the AniTool schema, or clip indices;
- the available resource-scoped capture binds no actor, AS, or INFO identity
  and observes no record dispatch or effect.

Accordingly, Actions explicitly record
`n3.animation.notify_markers_assigned = false`, and the importer creates no
timeline markers. The next format work must:

- establish track-mode-2 interpolation, source timing, loop behavior, and
  root-motion conventions from structural or runtime evidence;
- extend the bounded signal profiles only with evidence, then prove their
  character/member/clip linkage before creating markers: capture the
  winning BA/AS/INFO members, selected actor row, dispatch and an independent
  effect observation for at least two identified characters;
- validate bind/pose conversion across characters with different hierarchies,
  palette layouts, and scale tracks.

The distinct [runtime evaluator](RUNTIME-ANIMATION.md),
[root-motion](ROOT-MOTION.md), and
[attachment](ATTACHMENT-EVIDENCE.md) evidence records state their own
source-only results, unsupported cases, runtime blockers, and next probes.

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

### Attachment evidence graph (read-only)

`n3_blender.attachment_graph` is a pure-Python research representation, not a
Blender import or a native writer. `build_attachment_graph` accepts two already
parsed `PackageFile` objects and caller-supplied **relative logical** archive
identities; it does not inspect their host paths. Archive occurrence and
member-table index, not a name or content hash, distinguish occurrences.
Immutable identities cover descriptors, models, textures, effects, animation
members and their clips/bones, model palettes and entries, opaque companions,
table rows, character/loadout contexts, asset/runtime instances, and sockets.
The inventory creates the structural identities supported by its parsers;
it does not invent table rows, instances, sockets, or bindings. Names shared
between a palette and bone do not create an edge between them.

The separate `n3.attachment-occurrence-inventory` version 1 records selected
character/weapon pairs, descriptor, model, animation, indexed bone/palette,
effect and dependency occurrences with deterministic redacted locators. It
retains duplicates and ambiguity rather than treating equal names or content
hashes as a unique runtime occurrence. Its `complete` flag covers selected
paired-archive discovery and classification only; unpaired and other archives,
initialization tables and global absence are not implied. The binding report
adds explicitly scoped initialization-table and item candidates separately.

Nodes, typed edges, source locations and binding evidence use the labels
**observed**, **inferred**, **preview-only**, and **unknown**. A descriptor's
recorded reference is observed; mapping `.dds`/`.bmp` to `.36t` is inferred.
The graph preserves each reference occurrence and its byte range. Lookup
records the searched archive and one of `resolved`, `missing`, `ambiguous`,
`unsafe`, `unsupported`, or `error`, retaining every matching member occurrence even
when names and payload hashes coincide. A uniquely matched model rejected by
the bounded model parser is unsupported but remains an alternative; ambiguous
models remain ambiguous. `resolved` is a scoped lookup outcome, not proof of
runtime use or attachment, and textures/effects are not decoded by this graph.
An effect missing from the selected resource archive is not necessarily
absent from other packages or loose resources. Descriptor parse rejection is
reported separately; nested references that the existing parser cannot decode
are not fabricated.

An explicit `BindingRecord` requires a character or loadout occurrence, a
separate asset/runtime instance, an indexed source bone or socket, and a local
transform with explicit matrix layout, vector convention, axes, handedness,
space, and units. Its `is_proven` check also requires observed relationship
records or runtime captures with subject-specific evidence for the
character/asset link, asset/socket link, transform, and convention. Name or
hash matches, ordinary source records, inferred evidence, and preview-only
evidence cannot satisfy those claims. The check is only an
**evidence-completeness** test of explicitly supplied claims; it does not verify
their interpretation, establish in-game correctness, or authorize parenting.

Archive, member, and external evidence identities reject absolute paths,
traversal, unsafe separators, and Windows device paths. `to_dict()` and
`to_json()` sort their output deterministically and replace paths, symbols, and
references with hashes; they include no source byte buffers or host source
labels. Explicit transform values and structural metadata remain present, and
hashes are not a confidentiality guarantee. Do not commit individual private
member names, decoded payloads, or a full private graph.

`load_static_resource_pair(resource_path, texture_path)` and
`load_static_resource_library(resource_path, texture_path)` accept an explicit
pair, including the weapon-style `res_weapons.pak` / `tex_weapons.pak` names.
The texture selection still uses case-insensitive sibling lookup and rejects
case-folded ambiguity; selecting the same physical file twice is rejected.
Omitting the second path retains existing `_res.pak` to `_tex.pak` discovery
and its ambiguity rules. The explicit pair may reside in different directories;
callers remain responsible for selecting trusted files.

One read-only local check of the selected weapon pair, with no extracted
members or saved graph, produced the following **aggregate observations**:

| Population | Count |
| --- | ---: |
| Descriptor / model / texture member occurrences | 114 / 114 / 225 |
| Graph nodes / edges / dependency-reference occurrences | 908 / 1,526 / 801 |
| Resolved model / texture references | 114 / 506 |
| Effect references missing in the selected resource archive | 181 |
| Descriptor parser rejections | 0 |
| Attachment bindings | 0 |

The resource and texture archive SHA-256 values were respectively
`876ad3f23d96956398543e0ff0acbd78035151ca4b3c67a2071a5865fc39b4f2` and
`b140b5dce3df974537c43de4c766e034683bcf10047f7f887917090243d6ffb9`.
These counts do not infer a character, socket, transform, or effect location.

### Detached occurrence preview (read-only)

`n3_blender.attachment_preview` accepts a separately selected resource/texture
pair and an explicit descriptor occurrence copied from the graph inventory.
The selection JSON contains the pair's `resource_archive` and
`texture_archive` locator objects and one `members` descriptor object as
`descriptor`. Archive path hashes, archive occurrence numbers, and archive
hashes must match the independently supplied pair labels; the descriptor's
member-table index, path hash, size, and content hash must all match the
reparsed package. Logical archive paths and occurrence numbers are
caller-supplied inventory labels, not fields encoded in a PAK.

Preflight rebuilds the graph before creating Blender data. It requires one
resolved, nonempty marker-1 model and equal model-record/material-pass counts.
Each `.dds`/`.bmp` reference is resolved separately by its source offset and
pass/slot occurrence, with the inferred `.36t` suffix and complete member
identity. Same-stem names in different directories are never substituted.
Unsafe or unsupported references and texture parse failures block the preview;
missing or ambiguous textures permit only an explicitly requested, entirely
untextured diagnostic. Texture references in opaque pass tails remain
metadata-only and are not assigned a material slot; embedded model-material
texture references are retained but never used as a fallback.

`import_scene.n3_detached_attachment` creates a separate asset collection and
an unparented collection-instance object. It never uses a bone name for
placement, parenting, constraints, or weights. A failed scene construction
removes only newly created Blender data. The collection and instance retain
JSON provenance in `n3.attachment.metadata`, including archive/member
identities and hashes, decompressed member offsets, reference/pass offsets,
dependency alternatives, profiles, diagnostics, and preview assumptions.
The `(x, -z, y)` conversion, scale, material roles,
and record-order pass assignment are preview hypotheses; the socket,
attachment-local transform, and character relationship are explicitly
unknown. Synthetic Action-switching and save/reopen checks do not establish
runtime binding, visual correctness, or a writer.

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
finds 3,784 valid descriptor/model candidates. Every corresponding model
parses as marker `1`, totaling 7,964 mesh records and 14,196,335 vertices.
No descriptor, package, or resolved model fails its bounded reader.
Twenty-seven candidates name a missing texture, but only outside their declared
passes, so the importer records those names as
`n3.unresolved.unused_textures` instead of warning about them. Forty-three have
unequal model-record/pass counts, and 500 `.bm` members have no resolved
descriptor. These figures prove bounded inventory
coverage, not semantic placement or complete texture/shader presentation.

The first complete private-corpus fixture for this profile is
`vz_my0_res1_res.pak` with its texture sibling. It contains 16 resolvable
descriptor/model pairs, 36 aggregate mesh records, and 16 referenced texture
members. Fifteen models have equal model-record and descriptor-pass counts.
`P_OC_HW00.BM` has seven records for four passes, so its geometry is retained
while ordered pass assignment is disabled and surfaced as an explicit issue.
The Blender profile is therefore an **unplaced model library**, not a level
scene. Embedded model transforms are kept as metadata, as in loose `.bm`
imports; no package-level placement transform is inferred.

## `.BSMAP` terrain heightfields

All 36 observed level `res1` packages contain one `.BSMAP` member with the same
big-endian header profile:

| Offset | Type | Observed meaning |
| ---: | --- | --- |
| `0x00` | `char[4]` | `FCM\0` |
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
model, descriptor, and texture load for every used catalog name resolves all
159,450 placements through the supported marker-1 static profile. If a used
name could not enter that profile, the Blender importer would emit named
issue-bearing markers for it rather than silently dropping records.

The packed transform interpretation remains **Inferred**:

- the first byte spans all `0..255`, with `0`, `64`, `128`, and `192` common,
  and is previewed as `byte / 256` turns about source Y, clockwise seen from
  above. The direction is measured: of 506 diagonal wall, fence, and railing
  pieces in 18 maps that sit next to an identical copy with the same yaw, 467
  line up with that copy this way round and 4 line up the other way;
- the final three bytes are equal in 156,000 of 159,450 records (97.8363%),
  strongly supporting XYZ scale. Byte `50` is the most common uniform tuple
  and is previewed as scale `1.0`, so nonzero values use `byte / 50`;
- any zero scale component retains identity scale in Blender. It is never
  allowed to collapse an instance and hide the source evidence;
- source scale axes become Blender `(X, Z, Y)` after the established axis
  conversion. The original four packed bytes remain on every object, and the
  operator can disable inferred yaw and scale entirely.

Exactly 196 Y fields use eight bit patterns between `0x4EFFFFFA` and
`0x4F000002`, around float `2^31`; only `0x4EFFFFFB` in that range is absent. They are classified as special height
states, not ordinary world coordinates. Blender preserves the original bits
and uses the section-1 bilinear terrain sample as an explicitly labeled
preview height where available, or zero when no valid sample exists.
Blender integer properties are signed, so instance, parent, and skin IDs above
`0x7FFFFFFF` are stored as the equivalent negative 32-bit value.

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
[export schema](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp/blob/main/docs/schemas/n3-blender-export-v1.schema.json); it is intentionally not
duplicated here while no exporter exists.

## Current unknowns

- Meanings of unlabelled header fields, compact-record fields, material tail
  flags, stream trailers, and optional `.bm` record trailers.
- `.skin` secondary material structures, unresolved lookup rules, shader
  semantics, cubemap presentation, and effect-specific behavior.
- Meanings of character `.ba` fixed-field padding, unassigned bind-metadata
  floats, mode `2`, original clip names, source frame rate, duplicate-frame
  key semantics, trailing payload profiles, and interpolation details beyond
  the preview; signal parameter semantics, time base, dispatch and exact
  character/member/clip linkage despite the bounded AS/INFO readers.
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
