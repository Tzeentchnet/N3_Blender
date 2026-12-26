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
project's
[BLENDER-MODDING.md](https://github.com/Tzeentchnet/N3-Ninety-Nine-Nights-Recomp/blob/main/docs/BLENDER-MODDING.md)
remain unchanged.

This roadmap is both the prioritized execution queue and the evidence and
acceptance contract.

### Priority and status

- **P0** - current milestone or prerequisite;
- **P1** - next coverage or correctness milestone;
- **P2** - deferred research;
- **P3** - writer/export work blocked by earlier evidence;
- checked items are validated baselines and remain regression-tested.

## Established baseline

The current read-only implementation already provides:

- [x] Strict package-backed character meshes, bone palettes, weights, armatures,
  materials, bind poses, and animation tracks;
- [x] Explicit exact-stem and numeric-suffix animation linkage across all 3,122
  character candidates in the owned corpus;
- [x] 105 candidates passing the current complete model/palette/animation gate;
- [x] No, representative, selected-index/range, and all-source-clip Action modes;
- [x] One validated 75-bone character profile with all 162 source clips persisted
  as ordered Actions;
- [x] Terrain geometry and layered material previews;
- [x] Auxiliary terrain grids, prop placement, navigation, static camera-state
  previews, and prop-attribute diagnostics;
- [x] Source hashes, format profiles, preserved unknown data, and Blender
  save/reopen tests.

These are importer capabilities, not writer invariants.

## 0.14.1 foundation validation

The `0.14.1` prerelease, published on 19 November 2026, extended the historical
`0.14.0` read-only baseline. The source manifest is now `0.14.2`, an ungated
candidate that fixes import safety, path privacy, model transforms, prop
rotation, character rigs, and documentation. It also reads 15 more material
files, so every prop placed in the 36 levels now imports. The file parsers read
the same formats, but imported models, levels, and rigs differ from `0.14.1`. `0.14.0` had eight imports; current source has
nine imports, zero exports, no native writer, and no recomp receipt consumer.
The current manifest lists 52 explicit paths and the implicit manifest makes
53 archive files. The historical aggregate-only version-1 snapshot
`docs\snapshots\character-animation-0.14.0.json` has SHA-256
`dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`.
Two private `--check` runs matched the 36-pair, 3,121-candidate baseline with
byte-identical 103-byte comparison JSON. Of 67 unique animation payloads,
49 are accepted, 11 have unexplained trailing data, and seven fail the
current inverse-bind profile. See [the format notes](FORMATS.md#character-animation-corpus-and-linkage)
for the exact command, padding counts, pins, and limitations.

The initial snapshot comparison used recomp commit
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`; release provenance requires
separately pinned inputs. The 19 November 2026
[hosted push run 44497340271](https://github.com/Tzeentchnet/N3_Blender/actions/runs/44497340271)
for add-on commit `08201aeca8dc3c8985ef09355ac88beeed0e5305` passed on
`ubuntu-24.04` and `windows-2022`. The run shows an older ID for that commit,
from before a history cleanup on 25 December 2026. Each Python 3.13 job reported 456 tests,
with seven skipped on Ubuntu and two on Windows; no artifacts were uploaded.
It covers that commit only, not later changes, Blender, or the private corpus.
On 19 November, local runs under system Python 3.12.10 and Blender's bundled
Python 3.13.13 each reported 456 tests with two skipped. A Blender 5.2.2
synthetic source/save-reopen smoke also passed on the working tree; the
private preview comparison described below remains `preview-regression-only`.
Neither result completes stable release acceptance. A source-matching ZIP may
be published as a GitHub prerelease when its Blender build, archive check, and
isolated install pass and its open gates are disclosed. Clean-pinned
source/save-reopen, complete applicable format-corpus, visual, and in-game
gates remain open for stable release approval.

## Evidence matrix

Status applies only to the stated evidence scope; a completed inventory does
not complete the corresponding runtime or Blender milestone.

| Scope | Status and concrete evidence | Missing gate / next discriminating experiment |
| --- | --- | --- |
| Character corpus | **Completed, source classification:** 36 pairs, 3,122 candidates, 67 unique BA payloads; 49 accepted, 11 trailing-data and seven inverse-bind rejections. Current snapshot SHA-256 `a86c062c0c437a66048ec910c5590abfbccbe846192d84d1d23f2f964ad55fa5`; hierarchy tolerance `1e-3`, worst selected error below `8e-6`. | Complete applicable non-character format-corpus acceptance remains a release prerequisite; never admit rejected profiles through fallback. |
| Deformation | **Preview-only:** six eligible 75/91/94-bone pairs, 71 candidate occurrences and 54 private Blender samples; snapshot SHA-256 `d25e357d159cd700c115ba2fca5f5475af609073d5e3ee3c8972d8e44cd97ba3`. Bone preview limits pass; exact per-profile bone and vertex residuals are below. Metre, vertex-threshold and release approval remain false. | Establish units and coordinate conventions, apply justified vertex thresholds, verify visual/runtime deformation and real Action-switch/save/reopen behavior. |
| [Runtime evaluator](RUNTIME-ANIMATION.md) | **Observed, bounded:** trace-v3/route-v4 30/40/60 runs resolved one 75-bone/two-clip resource and retained 128 quaternion samples each, but stopped `identity_changed` with losses and no actor binding. Old v4 routes remain accepted as unverified; both readers validate present v4 provenance and apply matching loss/actor-generation correlation gates. | Diagnose post-setup identity and ABI, then capture at least two loss-free actor-bound profiles with a simulation clock and discriminating subframes/boundaries. Residuals are not conformance. |
| [Root motion](ROOT-MOTION.md) | **Completed source inventory; runtime blocked:** 49 strict payloads/565 occurrences contain 2,349/30,322 root tracks and 77,820/1,007,015 translation keys; snapshot SHA-256 `9335eeecb6416167979dbfcf21bc1ed441ee466a4b696496e491ebf5822a090b`. | Capture synchronized actor/root/child transforms and actual wrap events on two identified profiles. Consumption, accumulation and reset are unknown; no root extraction is implemented. |
| [Signals and clips](FORMATS.md#animation-types-signals-and-notify-status) | **Observed, pure codecs:** bounded AS-101/INFO-100 records preserve opaque data and have synthetic bounds tests. Of 18,618 records in 86 heuristic triples, 90 times are at or beyond candidate BA frame counts. Two later probes observed zero selection/dispatch/effect. | Link resolver-selected BA/AS/INFO, actor row and dispatch to an independent effect for two characters. Payload semantics, source FPS and clip names remain unknown; no markers are created. |
| [Attachments](ATTACHMENT-EVIDENCE.md) | **Observed/inferred:** the occurrence inventory retains ambiguity; 44/200 item rows have name-based weapon candidates. The detached, unparented Blender preview passed synthetic save/reopen. Three resolver probes have no actor, lifecycle or synchronized transform, so residuals are unmeasured. | Capture verified equipped and empty/alternate controls with actor/item/member/socket identity and synchronized matrices on two cases. No parenting is inferred. |
| Release and handoff | **Prerelease distribution permitted; stable release blocked:** `0.14.2` has nine read-only imports, zero exports, no native writer and `recomp_receipt_consumer = false`. | Each prerelease must identify the pushed commit and use the exact Blender-built ZIP that passes source/archive verification and isolated installation. Clean-pinned corpus, writer, staging, visual and in-game gates remain required for stable approval. |

The source checkout holds the three sanitized snapshots and report tools;
the ZIP ships the evidence documents but not snapshots, tools, or private
traces. Detailed tolerances, hashes and candidate limitations are in the linked
records. The hosted CI result above is synthetic packaging evidence, not
release acceptance.

## P0 - Foundation reproducibility and release readiness

### Corpus and repository alignment

- [x] Provide a pure-Python character/animation corpus report containing only
  aggregate counts, hashes, profiles, and stable rejection reasons.
- [x] Cover candidate linkage, shared animation members, unreferenced `.ba`
  members, bone/clip/key totals, fixed-field padding, and unsupported profiles.
- [x] Keep a machine-readable, non-retail aggregate snapshot so parser changes
  produce reviewable comparisons.
- [x] Cover every stable private-corpus rejection category with a focused
  synthetic fixture.
- [x] Keep the recomp documentation authoritative for repository boundaries,
  staging, receipt ownership, writer gates, and content rules.
- [x] Check local and shipped documentation links, version alignment, operator
  count, and read-only/export claims.
- [x] Mark candidate ZIP publications as GitHub prereleases and exclude
  `dist/` from source control.

The recorded corpus command, snapshot hashes, and rejection counts are
maintained in the [format notes](FORMATS.md#character-animation-corpus-and-linkage).
Release gates require clean pinned inputs and are summarized below.

### Continuous integration and release

- [x] Run pure-Python tests, compilation, manifest validation, and archive
  checks in CI.
- [x] Verify the configured workflow on a hosted push without uploading an
  artifact.
- [x] Document the ZIP build, verification, isolated-install, and GitHub
  prerelease commands.
- [x] Keep Blender 5.2.2 source/save-reopen and isolated-install validation as
  pinned local gates unless a trustworthy matching CI runtime is available.
- [ ] Run the `0.14.2` Blender 5.2.2 source/save-reopen, Blender-built ZIP, and
  isolated-install release gates against clean pinned inputs after all
  applicable corpus prerequisites pass.
- [x] Permit candidate ZIP uploads only as GitHub prereleases while stable
  gates remain open; attach the exact verified archive and disclose open gates.

**Exit gate:** ordinary regressions fail in CI, both repositories describe the
same baseline, and the Blender-specific release sequence passes on clean
pinned inputs without weakening any corpus, visual, runtime, writer, or
content gate.

## P0 - Active animation work

### A1. Character-animation corpus inventory

**Status: completed for the 0.14.0 read profile.**

- [x] Inventory every paired `*_char_res.pak` / `*_char_tex.pak` candidate that
  has a marker-2 model, descriptor, animation member, and complete required
  textures.
- [x] Parse each candidate with the strict character `.ba` profile or retain a
  stable, specific rejection reason.
- [x] Record aggregate bone, clip, frame, translation-key, rotation-key,
  scale-key, hierarchy, and opaque-field statistics without copying retail
  payloads into the repository.
- [x] Identify shared and variant animation profiles before broadening parser
  bounds.

**Exit gate:** every candidate in the owned corpus is classified
deterministically, and no unsupported profile enters Blender through a
fallback.

The gate passes: 3,122 candidates are classified; 174 use exact animation
linkage, 150 use the numeric-suffix fallback, and 2,798 have no link. Forty-nine
unique `.ba` payloads pass the strict profile, 18 remain explicitly
unsupported, and 105 complete candidates pass the current Blender import gate.

### A2. Selectable source-clip Actions

**Status: clip selection and save/reopen completed for the historical 0.14.0
Blender 5.2.2 baseline; neutral naming for representative Actions and the
0.14.2 source/save-reopen release gate remain open.**

- [x] Keep the current representative idle/locomotion/action candidates as a
  convenience mode.
- [x] Add bounded selection by source clip index and an explicit opt-in mode for
  importing all clips.
- [ ] Use deterministic neutral names such as `Clip_000` for every Action
  until original semantic names are proven. Selected and all modes use these
  names; representative Actions still include metric-selected candidate roles.
- [x] Preserve source clip index, frame count, key counts, track mode, source
  identity, and all timing limitations on every Action.
- [x] Keep one source frame mapped to one Blender frame until source timing is
  established.

**Exit gate:** imported Action counts, neutral names, frame ranges, and source
metadata match the parsed clip selection exactly and survive save/reopen.

Count, frame-range, and metadata checks passed for synthetic selected/all
profiles, a 91-bone 43-clip real profile, and the 75-bone 162-clip target.
Neutral naming remains open for representative Actions. The full target
persisted 162 ordered Actions, 121,500 layered F-curves, and 5,120,703
keyframes in a 48,509,105-byte scene.

### A3. Timing, interpolation, and root motion

**Status: active.**

#### Runtime timing and evaluator

- [ ] Prove the source frame rate and whether `frame_count` is a duration,
  sample count, or exclusive end frame.
- [ ] Determine track mode `2` translation, rotation, and scale interpolation
  at integer and subframe times.
- [ ] Determine quaternion normalization, sign/canonicalization, and
  shortest-path behavior.
- [ ] Determine the exact ordering and effect of repeated keys at one frame.
- [ ] Identify loop flags, transition metadata, first/last-frame rules, and
  clip completion behavior.
- [ ] Record discriminating evidence from more than one character and
  animation profile.
- [ ] Replace the `source_fps_unverified` preview hint only after the runtime
  convention is proven.
- [x] Reconcile route-v4 provenance across the recomp and add-on analyzers
  while retaining explicitly unverified historical routes.
- [ ] Validate the live hook ABI and actor/instance/BA identity, then obtain
  loss-free actor-bound captures for at least two identified profiles.
- [ ] Do not synthesize NLA tracks, transitions, or event markers from motion
  metrics.

#### Root motion

- [x] Inventory root-bone translation and rotation behavior across every
  strict animation profile.
- [ ] Distinguish locomotion displacement from ordinary body/root pose data.
- [ ] Prove whether the runtime consumes, removes, accumulates, or resets root
  motion at loop boundaries.
- [ ] Preserve original root motion in every import mode.
- [ ] Add an optional Blender preview or extraction mode only after the source
  convention is proven.

**Exit gate:** representative clips from multiple characters agree with
runtime timing and interpolation evidence, including first/last-frame and loop
behavior.

The bounded [runtime analysis](RUNTIME-ANIMATION.md) proves no evaluator
algorithm or source FPS. The [root inventory](ROOT-MOTION.md) is complete
only for the strict source profile; it cannot measure root consumption or
loop reset. The importer keeps `source_fps_unverified` and does not extract
root motion. It samples and rebases source poses for Blender Actions rather
than preserving identical source key tracks; the original source files remain
read-only.

### A4. Multi-character deformation validation

**Status: named source matrix and private Blender preview measurements;
metre-based vertex, visual, runtime, and release gates remain open.**

The source-only `tools\deformation_matrix.py` uses the public package,
character, model, and animation readers. The aggregate-only snapshot
`docs\snapshots\deformation-matrix-v1.json` records hashes and structural
measurements, not member names, host paths, matrices, vertices, or retail
bytes. Two runs produced the same 71,898-byte JSON, SHA-256
`d25e357d159cd700c115ba2fca5f5475af609073d5e3ee3c8972d8e44cd97ba3`.
Reproduce its byte-for-byte comparison using an owned corpus:

```powershell
python -B tools\deformation_matrix.py '<owned-corpus-root>' --check docs\snapshots\deformation-matrix-v1.json
```

In the measured corpus, 36 package pairs contain 3,122 descriptors, all
resolved candidates. Within the four bone/clip shapes selected for this matrix,
six distinct animation/model hash pairs pass the complete character parser
gate. They cover 71 of the 105 candidates that pass it across all shapes:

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
RMS distance `1.086e-5` over 61,053 vertices in source units. The snapshot records the 54 sampled animated poses as hash identities; the
separate Blender measurements below compare those selected poses. The
source-space self-checks neither apply metre targets nor establish visually or
runtime-correct deformation.

The comparison functions define per-bone maximum absolute matrix-component
error and RMS across 16 components and sampled frames, and per-vertex maximum
and RMS Euclidean position error across sampled frames. Aggregate maximum and
RMS fields are also available. Initial **regression/evidence targets**, not
proof of visual or runtime correctness, are per-bone maximum `1e-4` and RMS
`1e-5` in a common explicitly converted matrix basis, and per-vertex maximum
`1e-4 m` and RMS `1e-5 m` only after a justified metre conversion. Matrix
components mix dimensionless and translation units. The snapshot itself
reports no Blender or runtime comparison.

### Private Blender preview comparison

**Observed, preview-only:** Blender 5.2.2 selected each pair by the full
animation/model hashes in the snapshot, with 71 candidate occurrences and
71 distinct candidates. The independent oracle and Blender comparison
evaluated all six pairs and 54 selected samples in the
`blender-world-preview` basis, using the current `(x, -z, y)` and `0.01`
scale hypotheses. Each profile passed maximum bone-component `1e-4` and
maximum per-bone RMS `1e-5`. Vertex distances are **preview units**, not
validated metres; no vertex threshold was applied. Status is
`preview-regression-only`, `vertex_thresholds_applied = false`,
`metre_approved = false`, and `release_approved = false`.

The full hash pairs are explicit identities, not semantic character names:

| Profile (bones / clips; vertices) | Animation SHA-256 | Model SHA-256 |
| --- | --- | --- |
| 91 / 45; 9,915 | `4c76c5e1d3a99fe83377373458b8b90204a83e73bad9a903e546d0f257c90f76` | `62d88c4b2d6d67e7d36bb08704291d5b6e7c814d5665af7f65377fc1ebca4918` |
| 94 / 117; 9,502 | `723c66c02154cd172507627d7055fae25e94fc069f120c286a3430ddd5a021ff` | `9d61614871a68dd11273d6ecd40f836c342e1956274ae40e35c510525b2f61ea` |
| 91 / 43; 8,532 | `8b6429a4311c5b8e7a648a04e9ca63fbd76de6321e5c1dbbe85b1239dca79be0` | `24a8d7c360679015ac92e69ad5eaef63ed8cefdb93d5eb14d705d2b289093829` |
| 91 / 45; 9,591 | `c547554f9773bb07ada05b29631473c15c6dc51724daf5aa007754aede601d1e` | `9f4c3bfe0a331012193af0cc1bb274945a1a64d807041bae4eda66c2f1456d7c` |
| 91 / 43; 10,986 | `d3904f0be068099c2b9610387d0b71f5cc7a3ecb58fe780d1ae3b83d1de9bdea` | `3712379fc907e2b1a94d8100ab93d23ad42c3dd45144420b5f3f609694a4ee72` |
| 75 / 162; 12,527 | `f0ef7231912e399bf226e13502b1de7e0b99957feecff895eb732eb3fe396d58` | `14158e77a52d8ad32845a94d60d4d38322c88eb438f43397666af90353a3ad5d` |

For each row, bone values are maximum absolute matrix-component error,
pooled component RMS, and maximum per-bone RMS; vertex values are maximum
distance, pooled distance RMS, and maximum per-vertex RMS, all in the
unverified preview basis:

| Bones / clips; vertices | Samples | Bone max | Bone RMS | Max bone RMS | Vertex max | Vertex RMS | Max vertex RMS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 91 / 45; 9,915 | 9 | `5.507269569937634e-6` | `4.7370084252219756e-7` | `1.3204569546876525e-6` | `3.739880892814897e-6` | `6.344989598826259e-7` | `1.9745400326221472e-6` |
| 94 / 117; 9,502 | 6 | `1.3289303408714481e-5` | `1.238049685185533e-6` | `5.1131327620776215e-6` | `1.4205050498776246e-5` | `3.1081407118904103e-6` | `1.295603480571596e-5` |
| 91 / 43; 8,532 | 9 | `8.13570882812753e-6` | `6.304238251100881e-7` | `2.6302323388759316e-6` | `4.872613693915409e-6` | `7.383255605321425e-7` | `3.1777893911799937e-6` |
| 91 / 45; 9,591 | 10 | `1.372925236250988e-5` | `8.166760297936771e-7` | `3.150298298242901e-6` | `7.767613903161652e-6` | `1.1478940481561396e-6` | `5.690173088089592e-6` |
| 91 / 43; 10,986 | 7 | `2.4206112709812544e-6` | `3.885738920317334e-7` | `5.651491360051447e-7` | `2.5499185423424377e-6` | `6.106551406865056e-7` | `1.7638650773634777e-6` |
| 75 / 162; 12,527 | 13 | `7.808821963495305e-6` | `6.435887211091958e-7` | `2.5988009102427466e-6` | `4.771565214526695e-6` | `8.15818725872762e-7` | `3.556717166553508e-6` |

Across 75,584 matrix components, maximum/RMS is
`1.372925236250988e-5` / `7.24659650273686e-7`; maximum per-bone RMS is
`5.1131327620776215e-6`. Across 558,698 vertex samples, maximum/RMS is
`1.4205050498776246e-5` / `1.263548091146128e-6`, with maximum per-vertex
RMS `1.295603480571596e-5` preview units. These are not runtime residuals.
Up to `0.14.1` the bone maximum was `3.674e-6`. It rose because bones now keep
their source direction, which Blender stores as 32-bit head, tail, and roll
values; importing with the old rest orientation gives `3.285e-6`.

To repeat in an isolated Blender profile without saving the private scene:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender.exe>' `
  -PrivateDeformation -CorpusRoot '<owned-packed-resource-root>'
```

The aggregate-only JSON reports `preview-regression-only` and the three false
approval fields above; its deliberate exit code `2` means no release gate is
approved, even when bone thresholds pass. The separate synthetic Blender
Action-switch/save-reopen and detached-preview smokes passed; neither proves
private visual or runtime behavior.

Execution checklist:

- [x] Define a hash-identified six-pair validation matrix covering different
  bone counts and palette layouts without promoting shared-member rejections.
- [x] Measure all 54 selected private Blender samples against the independent
  oracle and retain the preview-only approval state.
- [ ] Add an eligible shared-`.ba` deformation case if a separately supported
  model profile becomes available.
- [ ] Extend the comparison to justified units and separately approved vertex
  thresholds, rest/bind behavior, repeated evaluation, and representative
  viewpoints.
- [ ] Validate private Action switching and save/reopen without treating an
  endpoint as a proven loop boundary; synthetic smoke is not that gate.
- [ ] Validate repeated-frame keys visually only after runtime semantics are
  established.
- [ ] Establish timing, interpolation, scale, coordinate, and deformation
  behavior against runtime and isolated in-game evidence.
- [ ] Keep missing palette bones, singular binds, unsupported track modes, and
  malformed keys as explicit failures.
- [ ] Revisit the seven non-orthonormal-bind payloads only under a separately
  proven matrix profile.

**Exit gate:** representative characters remain undistorted across rest poses
and multiple clips, with measurable matrix and skinning regressions, and the
separate runtime/visual evidence requirements remain satisfied.

### A5. Animation signals and semantic linkage

**Status: bounded source readers complete; runtime linkage and Blender
representation blocked.**

#### Runtime linkage

- [ ] Trace runtime references to the 42 AniTool signal kinds and their
  parameter layouts.
- [ ] Search `.ba` trailing profiles, other package members, character/state
  data, and runtime tables for bounded signal records.
- [ ] Identify record counts, offsets, byte order, frame/time fields, signal
  kinds, parameter payloads, and unknown ranges.
- [ ] Prove the exact character package, animation member, and clip-index
  linkage.
- [ ] Determine whether signal frames share the transform-track time base.
- [x] Keep the 11 trailing `.ba` payloads unsupported until their extra bytes
  are decoded or explicitly separated from animation signals.

Eighty-five unique AS-101 payloads currently contain 4,300 groups and 18,477
retained records. Same-family matching produces 86 heuristic BA/AS/INFO
triples and 18,618 same-index records; these counts are not runtime linkage.
Two foreground-unowned probes observed no selection, dispatch, or effects.
The [format evidence](FORMATS.md#animation-types-signals-and-notify-status)
retains the exact inventory and limitations.

#### Blender representation

- [x] Define typed pure-Python AS-101 and INFO-100 records without `bpy`.
- [x] Add malformed/bounds tests and redistributable synthetic fixtures.
- [x] Preserve unknown parameters, opaque ranges, source offsets/hashes, and
  source bytes in memory without adding a writer.
- [ ] Add neutrally named timeline markers only for proven records.
- [ ] Map proven signal kinds to descriptive marker metadata without
  triggering sounds, particles, damage, weapons, or gameplay behavior.
- [x] Record `n3.animation.notify_markers_assigned = false` for current
  profiles, none of which has proven signal linkage.

#### Clip names and animation types

- [ ] Locate the runtime mapping between the 27 animation types, animation
  indices, and source clip indices.
- [ ] Determine whether names and types vary by character, loadout, or state.
- [x] Retain `Clip_###` labels for selected and all-source-clip Actions until
  the mapping is deterministic and ambiguity-safe.
- [ ] Store recovered semantic labels as metadata separately from stable
  source indices.

**Exit gate:** at least two independent characters expose matching parsed
signal records whose runtime effects occur on the predicted clips and frames;
marker count, frame, type, parameters, and source identity then match those
records exactly and survive save/reopen.

No record currently has the required runtime linkage, so the importer creates
no notify markers.

## P0 - Active attachment work

The source graph and [binding investigation](ATTACHMENT-EVIDENCE.md) retain
44 name-based item candidates and explicit ambiguities. The occurrence
inventory and an explicitly selected detached preview are implemented; synthetic
save/reopen passed. No controlled actor/attachment/socket transform has been
measured, so animated binding and private visual gates remain open. Assets
remain unparented.

### B1. Attachment evidence inventory

- [x] Inventory indexed animation bones and model palettes across validated
  character profiles.
- [x] Record repeated bone and asset candidates without assigning socket
  semantics from names alone.
- [x] Inventory the selected weapon pair, character `.bin` companions,
  descriptors, effects, and available initialization-table occurrences while
  keeping unscanned scopes explicit.
- [ ] Find explicit character/loadout-to-attachment asset relationships.
- [ ] Recover socket or bone identifiers and attachment-local transforms from
  format or runtime evidence.
- [x] Record ambiguous and unresolved relationships without parenting.

Bone names alone are not sufficient evidence for a hand, weapon, shield,
back, effect, or accessory socket.

### B2. Attachment asset resolution

- [x] Recognize weapon and accessory package-name candidates and inventory
  the selected weapon pair.
- [ ] Identify accessory and secondary-model packages containing attachable
  assets using evidence beyond names.
- [x] Resolve or explicitly report missing and ambiguous `.skin -> .bm -> .36t`
  dependencies for selected diagnostic assets using the existing
  case-insensitive rules.
- [x] Preserve archive/member occurrence locators, hashes, format profiles,
  material limitations, and unresolved dependencies.
- [ ] Recover character/loadout-to-asset relationships and attachment-local
  transforms from source data or runtime evidence.
- [x] Keep ambiguous assets detached and visibly diagnosed.

### B3. Blender attachment representation

- [x] Import each diagnostic attachment as a separate collection so its source
  identity and preview transform remain independent from the character mesh.
- [ ] Create bone parenting or a constraint only when both the socket and
  local transform are evidence-backed.
- [x] Preserve source occurrence identity, asset hashes, package members, and
  confidence/limitation metadata.
- [x] Provide a non-parented diagnostic preview when asset resolution succeeds
  but socket binding does not.

The source socket identifier and attachment-local transform cannot be
preserved until evidence identifies them. No mesh joining, armature-weight
fabrication, or name-only auto-parenting is allowed.

### B4. Animated attachment validation

- [ ] Verify that an attached asset follows the intended bone through multiple
  clips without drift, mirroring, scale errors, or basis changes.
- [ ] Test rest pose, first/last frames, loops, and clips with large hand or
  body motion.
- [ ] Validate more than one character or loadout.
- [ ] Save and reopen scenes while retaining collection instances, parent
  bones, constraints, transforms, and source metadata.

**Exit gate:** at least one evidence-backed attachment on more than one
character or loadout remains correct across representative animations and a
save/reopen cycle.

The gate is blocked because no socket/local transform or controlled second
character/loadout case has been proven; no parenting or constraint is
assigned.

## P1 - Unsupported character and animation profiles

- [ ] Classify the 11 unique `.ba` trailing-data profiles by structure and
  relationship to the base tracks.
- [ ] Classify the seven non-orthonormal-bind payloads without weakening the
  strict affine profile.
- [ ] Investigate the 115 unsupported `.bm` headers, 21 unsupported
  mesh records, and 21 weight streams without bone indices.
- [ ] Keep marker-1 models on the static path unless skeletal evidence proves
  otherwise.
- [ ] Add a new named profile only after its complete corpus and Blender
  deformation gates pass.

**Exit gate:** every rejected profile either has a bounded reader with focused
synthetic tests or retains a stable, documented rejection reason.

## P1 - Models, materials, and textures

- [ ] Prove orientation, scale, normals, UVs, and transforms with
  representative Fx, Prop, Sky, root, and character in-game references.
- [ ] Decode remaining `.skin` secondary material structures and effect
  semantics.
- [ ] Determine cubemap, volume, array, mip, color-space, and alpha behavior.
- [ ] Recover tangent and binormal data where verified shaders require them.
- [ ] Investigate morph targets and dynamic character `.bin` companions.
- [ ] Keep preview shaders clearly separated from verified runtime material
  behavior.

**Exit gate:** representative Blender renders agree with captured runtime
presentation within documented limits while every applicable corpus reader
continues to pass.

## P2 - Deferred map and level research

The following work is intentionally logged but not active:

- [ ] Recover `.BSMAP` sections 4, 7-14, and 18, and determine section 17 beyond
  its terrain-height cross-check;
- [ ] Prove the exact terrain blend equation, detail UV frequency, and DXT3 alpha
  roles;
- [ ] Prove section-5 yaw/scale encoding, special-Y meaning, spatial
  quantization, parent/link behavior, and trailing event grammar;
- [ ] Determine `.NAV` face-flag and trailing-pair meanings;
- [ ] Determine the relationship between `.NAV`, `.BSMAP` section 6, collision,
  and walkability;
- [ ] Determine `PROPATTR.BSATTR` row orientation, values `0/1/2/5`, and the
  unassigned per-record integer before applying any footprint or collision;
- [ ] Recover the six `.CAM` category grammars, timing, lens-axis convention,
  and the two unassigned scalar fields before creating camera Actions;
- [ ] Recover semantic readers for `.set`, `.earth`, and `.mete`;
- [ ] Identify dynamic objects, events, effects, and non-static level
  relationships needed for a more complete reconstructed level;
- [ ] Revisit map or package writing only after the documented round-trip,
  reparse, mod-validation, staging, and in-game gates pass.

Current map readers, Blender adapters, CLI summaries, private-corpus checks,
and save/reopen regressions remain maintained. A map task may return to active
work when it fixes a regression, unblocks animation/attachments, or gains new
structural or runtime evidence.

## P3 - Constrained writers and mod handoff

No task in this section permits an export operator before every prerequisite
for its named profile passes.

### Static loose-asset writer first

- [ ] Select the smallest fully understood static `.bm`/`.skin` profile.
- [ ] Define typed serialization independently from Blender UI code.
- [ ] Preserve or explicitly block every unknown range and dependency change.
- [ ] Prove byte-identical unedited round trips across the complete named
  private corpus.
- [ ] Reparse edited synthetic and private outputs and validate every count and
  range invariant.
- [ ] Reject unsupported topology, attributes, material edits, and limits
  before writing.
- [ ] Write atomically only beneath `mods/<id>/files/data/`.

### Animation writer prerequisites

- [ ] Complete timing, interpolation, duplicate-key, loop, root-motion, clip
  linkage, and signal tasks above.
- [ ] Define fixed-field padding and all 30 bind-metadata preservation rules.
- [ ] Decide how absent or constant channels and quaternion signs round-trip
  without source normalization.
- [ ] Prove byte-identical unedited round trips across all 49 unique strict
  `.ba` payloads.
- [ ] Keep trailing and non-orthonormal profiles blocked until separately
  supported.
- [ ] Validate edited output through an isolated in-game route before exposing
  a writer.

### Receipt, staging, and runtime validation

- [ ] Emit deterministic `n3-blender-export.json` receipts beside `mod.toml`
  using the recomp's version-1 schema.
- [ ] Record exact target identity, producer versions, profiles, source/output
  paths and hashes, capabilities, preservation policy, validation, and
  limitations.
- [ ] Run `tools/mods.py validate` and `tools/mods.py stage --replace`.
- [ ] Verify staged manifests and hashes, then launch with isolated user and
  cache roots.
- [ ] Compare an unmodified export against the original route before testing
  edits.
- [ ] Coordinate any future receipt consumer with the recomp repository; the
  current stager deliberately ignores the optional receipt.

### Package writing

- [ ] Do not begin until alignment, compression, duplicate behavior,
  metadata/checksums, and deterministic reconstruction are proven.
- [ ] Evaluate whether a runtime overlay is safer than `.pak` repacking.

## Ongoing validation and release checklist

Every active milestone must continue to:

- [ ] Keep pure codecs independent from `bpy`.
- [ ] Add synthetic malformed fixtures for every new boundary and failure.
- [ ] Use synthetic redistributable fixtures in source control.
- [ ] Use retail assets only as private local validation inputs.
- [ ] Fail closed on malformed or unsupported data.
- [ ] Preserve source hashes, paths, profile versions, unknown bytes, and
  unassigned meanings explicitly.
- [ ] Label evidence as observed, inferred, preview-only, or unknown.
- [ ] Run focused tests, full Python tests, compilation, Blender background
  save/reopen, corpus validation, source/archive validation, and isolated
  installation as applicable.
- [ ] Verify the complete applicable private corpus before a release.
- [ ] Update `README.md`, `FORMATS.md`, this roadmap, and the extension version
  for each release.
- [ ] Confirm no export operator is registered unless a named writer profile
  has passed every documented gate.
- [ ] Never write into the extraction, recomp-owned output, or `out/game/`.
