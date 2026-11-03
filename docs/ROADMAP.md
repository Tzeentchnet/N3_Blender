# N3 Blender research roadmap

## Current direction

The active development focus is now:

1. animation timing/interpolation and signal-payload recovery;
2. weapon, accessory, and secondary-model attachments to character armatures.

Here, **attachment** means a game asset relationship that binds a separate
model to a character bone or socket. It does not mean a chat or filesystem
attachment.

Map import remains supported and regression-tested at the 0.13.0 baseline.
Further map-format expansion is deferred so animation and attachment work can
advance without mixing unrelated format hypotheses into the same milestone.

No exporter or native writer is enabled. The writer gates in the recomp
project's `BLENDER-MODDING.md` remain unchanged.

The prioritized, checkable execution list is maintained in
[the work queue](https://github.com/Tzeentchnet/N3_Blender/blob/main/TODO.md).
This roadmap remains the evidence and acceptance contract.

## Established baseline

The current read-only implementation already provides:

- strict package-backed character meshes, bone palettes, weights, armatures,
  materials, bind poses, and animation tracks;
- explicit exact-stem and numeric-suffix animation linkage across all 3,121
  character candidates in the owned corpus;
- 105 candidates passing the current complete model/palette/animation gate;
- no, representative, selected-index/range, and all-source-clip Action modes;
- one validated 75-bone character profile with all 162 source clips persisted
  as ordered Actions;
- terrain geometry and layered material previews;
- auxiliary terrain grids, prop placement, navigation, static camera-state
  previews, and prop-attribute diagnostics;
- source hashes, format profiles, preserved unknown data, and Blender
  save/reopen tests.

These are importer capabilities, not writer invariants.

## 0.14.1 foundation validation

The source manifest is `0.14.1`, an ungated candidate carrying the historical
`0.14.0` read-only baseline: eight imports, zero exports, no native writer,
and no recomp receipt consumer. The aggregate-only version-1 snapshot
`docs\snapshots\character-animation-0.14.0.json` has SHA-256
`dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`.
Two private `--check` runs matched the 36-pair, 3,121-candidate baseline with
byte-identical 103-byte comparison JSON. Of 67 unique animation payloads,
49 are accepted, 11 have unexplained trailing data, and seven fail the
current inverse-bind profile. See [the release procedure](RELEASE.md) for
the exact command, padding counts, pin, and limitations.

The initial snapshot comparison used recomp HEAD
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`; the closeout integration pin is
`74897d56dfc9ed853a752a4ffd853040d63526a4`, with uncommitted changes in both
checkouts. Neither is clean release provenance. CI is configured for synthetic
Python/packaging checks, not Blender or the private corpus. ZIPs are local-only.
Blender 5.2.2 source/save-reopen, Blender-built archive, and isolated-install
gates for `0.14.1` remain required and unexecuted. Additional complete
applicable format-corpus, visual, and in-game gates also remain open.

## Closeout evidence matrix

Status applies only to the stated evidence scope; a completed inventory does
not complete the corresponding runtime or Blender milestone.

| Scope | Status and concrete evidence | Missing gate / next discriminating experiment |
| --- | --- | --- |
| Character corpus | **Completed, source classification:** 36 pairs, 3,121 candidates, 67 unique BA payloads; 49 accepted, 11 trailing-data and seven inverse-bind rejections. Snapshot SHA-256 `dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`; hierarchy tolerance `1e-3`, worst selected error below `8e-6`. | Complete applicable non-character format-corpus acceptance remains a release prerequisite; never admit rejected profiles through fallback. |
| Deformation | **Partial, source-only:** six eligible 75/91/94-bone animation/model pairs cover 71 candidate occurrences and 54 sampled poses; snapshot SHA-256 `accbc98b166999672ea628dd0bb54c33acca51ab858ee380200240f37ec7e28f`. Bind maximum/RMS `6.123e-5`/`4.695e-6`; rest-skin maximum/RMS `3.874e-5`/`1.086e-5` source units. | Compare actual Blender and runtime matrices and vertices on multiple profiles, switch Actions, save/reopen, and inspect visually. Proposed bone max/RMS targets `1e-4`/`1e-5` and vertex max/RMS `1e-4`/`1e-5` metres are not passed Blender gates. |
| [Runtime evaluator](RUNTIME-ANIMATION.md) | **Partial, bounded observation:** one 30-target resource capture retains 64 queue and 64 evaluator samples; 2,181 queue calls, 4,354 evaluator calls and 163,275 counted pose spans; queue/evaluator capacity drops 2,117/2,113 and invalid/lock drops zero. No pose values, actor or controller binding were captured. | Bind actual winning member and actor for at least two profiles; synchronize measured clock, clip and local outputs at integer/subframe times and boundaries. FPS, interpolation, duplicates, loops and completion remain unknown. |
| [Root motion](ROOT-MOTION.md) | **Completed source inventory; runtime blocked:** 49 strict payloads/565 occurrences contain 2,349/30,322 root tracks and 77,820/1,007,015 translation keys; snapshot SHA-256 `9335eeecb6416167979dbfcf21bc1ed441ee466a4b696496e491ebf5822a090b`. | Capture synchronized actor/root/child transforms and actual wrap events on two identified profiles. Consumption, accumulation and reset are unknown; no root extraction is implemented. |
| [Signals and clips](FORMATS.md#animation-types-signals-and-notify-status) | **Partial, static/source:** 85 AS payloads contain 4,300 groups and 18,477 records; 86 heuristic BA/AS/INFO triples represent 640 occurrences. Ninety of 18,618 candidate record times are at or beyond the BA frame count. | Link resolver-selected BA/AS/INFO, actor row and dispatch to an independently observed effect for at least two characters. Payload semantics, source FPS and clip names remain unknown; no notify markers are created. |
| [Attachments](ATTACHMENT-EVIDENCE.md) | **Partial, source candidates:** 44 of 200 item rows resolve by an inferred name rule; four existing resource traces contain no usable attachment transforms, so residuals are unmeasured. | Capture equipped and empty/alternate controls with verified actor/item/member/socket identity and synchronized matrices; repeat on another character or loadout. Candidate assets remain detached and no parenting is inferred. |
| Release and handoff | **Blocked:** `0.14.1` has eight read-only imports, zero exports, no native writer and `recomp_receipt_consumer = false`; its ZIP is a local CI candidate only. | Establish clean pinned inputs and all applicable corpus gates, then run Blender 5.2.2 source/save-reopen, Blender-built ZIP and isolated install. Writer, staging, visual and in-game gates require separate evidence. |

The source checkout holds the three sanitized snapshots and report tools;
the ZIP ships the evidence documents but not snapshots, tools, or private
traces. Detailed tolerances, hashes and candidate limitations are in the linked
records. A published or hosted CI run has not been observed.

## Active animation work

### A1. Character-animation corpus inventory

**Status: completed for the 0.14.0 read profile.**

- Inventory every paired `*_char_res.pak` / `*_char_tex.pak` candidate that
  has a marker-2 model, descriptor, animation member, and complete required
  textures.
- Parse each candidate with the strict character `.ba` profile or retain a
  stable, specific rejection reason.
- Record aggregate bone, clip, frame, translation-key, rotation-key,
  scale-key, hierarchy, and opaque-field statistics without copying retail
  payloads into the repository.
- Identify shared and variant animation profiles before broadening parser
  bounds.

**Exit gate:** every candidate in the owned corpus is classified
deterministically, and no unsupported profile enters Blender through a
fallback.

The gate passes: 3,121 candidates are classified; 173 use exact animation
linkage, 150 use the numeric-suffix fallback, and 2,798 have no link. Forty-nine
unique `.ba` payloads pass the strict profile, 18 remain explicitly
unsupported, and 105 complete candidates pass the current Blender import gate.

### A2. Selectable source-clip Actions

**Status: completed for the historical 0.14.0 Blender 5.2.2 baseline; the
0.14.1 source/save-reopen release gate has not been rerun.**

- Keep the current representative idle/locomotion/action candidates as a
  convenience mode.
- Add bounded selection by source clip index and an explicit opt-in mode for
  importing all clips.
- Use deterministic neutral names such as `Clip_000` until original semantic
  names are proven.
- Preserve source clip index, frame count, key counts, track mode, source
  identity, and all timing limitations on every Action.
- Keep one source frame mapped to one Blender frame until source timing is
  established.

**Exit gate:** imported Action counts, frame ranges, and source metadata match
the parsed clip selection exactly and survive save/reopen.

The gate passes for synthetic selected/all profiles, a 91-bone 43-clip real
profile, and the 75-bone 162-clip target. The full target persists 162 ordered
Actions, 121,500 layered F-curves, and 5,120,703 keyframes in a 48,509,105-byte
scene.

### A3. Timing, interpolation, and root motion

**Status: active.**

- Determine what track mode `2` means at runtime instead of assuming Blender
  linear interpolation is exact.
- Search engine data and runtime evidence for source frame rate, clip naming,
  loop flags, transitions, and event markers.
- Separate locomotion root displacement from in-place body motion only after
  the source convention is proven.
- Preserve root motion as source data even when a preview mode optionally
  extracts it.
- Do not synthesize NLA tracks, transitions, or event markers from motion
  metrics.
- Use the recovered 27 animation-type and 42 AniTool signal-kind schemas only
  as vocabulary until their runtime payload and exact package/member/clip
  linkage are proven.

**Exit gate:** representative clips from multiple characters agree with
runtime timing and interpolation evidence, including first/last-frame and loop
behavior.

The bounded [runtime analysis](RUNTIME-ANIMATION.md) proves no evaluator
algorithm or source FPS. The [root inventory](ROOT-MOTION.md) is complete
only for the strict source profile; it cannot measure root consumption or
loop reset. `source_fps_unverified`, neutral `Clip_###` names, source root
tracks and the absence of extracted root motion remain unchanged.

### A4. Multi-character deformation validation

**Status: parser-eligible evidence matrix and pure-Python measurements;
Blender deformation, save/reopen, Action switching, visual, and runtime gates
remain open.**

The source-only `tools\deformation_matrix.py` uses the public package,
character, model, and animation readers. The aggregate-only snapshot
`docs\snapshots\deformation-matrix-v1.json` records hashes and structural
measurements, not member names, host paths, matrices, vertices, or retail
bytes. Two runs produced the same 71,919-byte JSON, SHA-256
`accbc98b166999672ea628dd0bb54c33acca51ab858ee380200240f37ec7e28f`.
Reproduce its byte-for-byte comparison using an owned corpus:

```powershell
python -B tools\deformation_matrix.py '<owned-corpus-root>' --check docs\snapshots\deformation-matrix-v1.json
```

In the measured corpus, 36 package pairs contain 3,122 descriptors and 3,121
resolved candidates. Six distinct animation/model hash pairs meet the current
complete character parser gate for 71 candidate occurrences:

| Bones / clips | Eligible candidates | Linkage | Records / vertices | Largest palette |
| --- | ---: | --- | --- | ---: |
| 75 / 162 | 21 | exact | 7 / 12,527 | 34 |
| 91 / 43 | 5 | exact | 8 / 8,532 | 49 |
| 91 / 43 | 9 | exact | 8 / 10,986 | 35 |
| 91 / 45 | 13 | numeric suffix | 8 / 9,915 | 33 |
| 91 / 45 | 9 | exact | 8 / 9,591 | 32 |
| 94 / 117 | 14 | numeric suffix | 7 / 9,502 | 34 |

These are payload-pair profiles and candidate occurrences, not six proven
gameplay characters. The snapshot also records inferred parent-index and
palette fingerprints, hierarchy-depth/branch statistics, record layouts,
influence arities, unused palette entries, weighted bones, and record-transform
differences. Maximum inferred hierarchy depth is 12 for the 75- and 91-bone
cases and 13 for the 94-bone case. Exact and numeric-suffix linkage describe
the current resolver; neither proves runtime asset associations.

The 26 shared animation **member occurrences** have 104 candidate links, all
rejected by the model gate as unsupported headers. Fourteen shared members
have strictly accepted 15/40, 24/32, or 32/61-bone/clip animations and 32
exact-linked rejected candidates. The other 12 shared members have 72
numeric-fallback rejected candidates and separately fail the strict
inverse-bind animation profile. The model failure occurs first in the loader;
the independent animation parse is recorded separately rather than hidden.
Four additional 91/43 candidates have a strictly accepted animation but fail
the weights-without-bone-indices model gate. No shared-member rejection is
promoted to an eligible profile.

All six eligible profiles select clips by rotation travel and root-channel
coverage; four contain and sample repeated source keys. Five have nonzero
root translation and rotation travel. The 94/117 profile has root keys but
zero measured root travel; no motion is inferred from those keys. Rotation
travel uses shortest quaternion arcs and treats a dot product within `1e-15`
of one as equal. Nonzero root rotation is selected separately. The selection
samples each chosen clip's first, middle, and last frame, plus the selected
repeated frame and its in-range neighbors. These are neutral metric
selections, not semantic clip names or proof of loop behavior. None of the
six contains source scale keys; synthetic tests exercise scale instead.

The independent standard-library oracle composes source row-vector local
transforms and hierarchy, inverts binds using Gauss-Jordan elimination, resolves
each record's palette, and performs weighted skinning. It does not import or
call Blender's production global-pose or rebasing functions. Its optional
target-space rebase takes an explicit basis and the observed target rest
matrix. Source bind/hierarchy and rest-skin closure errors are recorded as
aggregate self-consistency checks, while sampled pose and skin results are
published only as hashes. Source coordinates, units, shared record space,
normalized weights, and preview interpolation remain hypotheses; these
checks are not Blender comparisons.
The numerical sample hashes use canonical big-endian float64 values; floating
math differences across runtimes or platforms can cause snapshot drift and must
be investigated rather than interpreted as runtime deformation evidence.

Across the six unique profiles, the source bind-deformation identity check has
maximum matrix-component error `6.123e-5` and pooled component RMS `4.695e-6`
over 533 bones. Rest-skin closure has maximum distance `3.874e-5` and pooled
RMS distance `1.086e-5` over 61,053 vertices in source units. The 54 sampled
animated poses have only hash identities, not measured Blender differences.
These source-space self-checks neither apply the proposed metre targets nor
establish a visually correct or runtime-correct deformation.

The comparison functions define per-bone maximum absolute matrix-component
error and RMS across 16 components and sampled frames, and per-vertex maximum
and RMS Euclidean position error across sampled frames. Aggregate maximum and
RMS fields are also available. Initial **regression/evidence targets**, not
proof of visual or runtime correctness, are per-bone maximum `1e-4` and RMS
`1e-5` in a common explicitly converted matrix basis, and per-vertex maximum
`1e-4 m` and RMS `1e-5 m` only after a justified metre conversion. Matrix
components mix dimensionless and translation units. The snapshot reports no
Blender or runtime comparison and does not mark these targets passed.

Remaining gates:

- In Blender 5.2, compare independently predicted per-bone matrices and
  per-vertex positions for the identified profiles at rest, selected high
  motion/root/repeated-key frames, and clip endpoints; record actual target
  rest matrices, coordinate conversion, scale, and vertex correspondence.
- Separately test Action switching, save/reopen, repeated evaluation, and
  multiple viewpoints without treating an endpoint as a proven loop boundary.
- Establish timing, interpolation, duplicate-key, scale, coordinate, and
  deformation behavior against runtime and isolated in-game evidence. Retain
  explicit failures for missing palette bones, singular binds, unsupported
  track modes, and malformed keys.

**Exit gate:** representative characters remain undistorted across rest poses
and multiple clips, with measurable matrix and skinning regressions, and the
separate runtime/visual evidence requirements remain satisfied.

## Active attachment work

The source graph and [binding investigation](ATTACHMENT-EVIDENCE.md) retain
44 name-based item candidates and explicit ambiguities. No controlled
actor/attachment/socket transform has been measured, and the dedicated
Blender attachment preview and animated save/reopen gates remain open.
Independently imported unresolved assets must remain detached.

### B1. Attachment evidence inventory

- Inventory bone names and non-deforming helper bones across validated
  character profiles.
- Search character, weapon, accessory, effect, descriptor, and package
  metadata for explicit relationships to those bones.
- Distinguish a repeated naming pattern from a proven socket meaning.
- Record candidate sockets and unresolved evidence without parenting objects.

Bone names alone are not sufficient evidence for a hand, weapon, shield,
back, effect, or accessory socket.

### B2. Attachment asset resolution

- Identify the package families that contain weapon, accessory, and other
  attachable models.
- Resolve their `.skin -> .bm -> .36t` dependencies with the same
  case-insensitive and ambiguity-safe rules used by existing imports.
- Recover character/loadout-to-asset relationships and attachment-local
  transforms from source data or runtime evidence.
- Keep ambiguous assets detached and visibly diagnosed.

### B3. Blender attachment representation

- Import each attachment as a separate collection so its source identity and
  local transform remain independent from the character mesh.
- Create bone parenting or a constraint only when both the socket and local
  transform are evidence-backed.
- Preserve source socket identifier, attachment transform, asset hashes,
  package members, and confidence/limitation metadata.
- Provide a non-parented diagnostic preview when asset resolution succeeds but
  socket binding does not.

No mesh joining, armature-weight fabrication, or name-only auto-parenting is
allowed.

### B4. Animated attachment validation

- Verify that an attached asset follows the intended bone through multiple
  clips without drift, mirroring, scale errors, or basis changes.
- Test rest pose, first/last frames, looping clips, and clips with large hand
  or body motion.
- Save and reopen scenes while retaining collection instances, parent bones,
  constraints, transforms, and source metadata.

**Exit gate:** at least one evidence-backed attachment on more than one
character or loadout remains correct across representative animations and a
save/reopen cycle.

## Deferred map work

The following work is intentionally logged but not active:

1. recover `.BSMAP` sections 4, 7-14, and 18, and determine section 17 beyond
   its terrain-height cross-check;
2. prove the exact terrain blend equation, detail UV frequency, and DXT3 alpha
   roles;
3. prove section-5 yaw/scale encoding, special-Y meaning, spatial
   quantization, parent/link behavior, and trailing event grammar;
4. determine `.NAV` face-flag and trailing-pair meanings;
5. determine the relationship between `.NAV`, `.BSMAP` section 6, collision,
   and walkability;
6. determine `PROPATTR.BSATTR` row orientation, values `0/1/2/5`, and the
   unassigned per-record integer before applying any footprint or collision;
7. recover the six `.CAM` category grammars, timing, lens-axis convention, and
   the two unassigned scalar fields before creating camera Actions;
8. recover semantic readers for `.set`, `.earth`, and `.mete`;
9. identify dynamic objects, events, effects, and non-static level
   relationships needed for a more complete reconstructed level;
10. revisit map or package writing only after the documented round-trip,
    reparse, mod-validation, staging, and in-game gates pass.

Current map readers, Blender adapters, CLI summaries, private-corpus checks,
and save/reopen regressions remain maintained. A map task may return to active
work when it fixes a regression, unblocks animation/attachments, or gains new
structural or runtime evidence.

## Validation and content rules

Every active milestone must continue to:

- keep pure codecs independent from `bpy`;
- use synthetic redistributable fixtures in source control;
- use retail assets only as private local validation inputs;
- fail closed on malformed or unsupported data;
- preserve unknown bytes and unassigned meanings explicitly;
- run focused unit tests plus Blender background save/reopen checks;
- verify the complete applicable private corpus before a release;
- avoid writing into the extraction, recomp-owned output, or `out/game/`.
