# N3 Blender work queue

This is the actionable checklist for work after release `0.14.0`; source
version `0.14.1` is an ungated candidate. The detailed evidence and acceptance
requirements remain in
[the research roadmap](docs/ROADMAP.md) and
[the format notes](docs/FORMATS.md). This file orders that work; it does not
weaken any format, content, or writer gate.

## Priority and status

- **P0** - current milestone or prerequisite;
- **P1** - next coverage/correctness milestone;
- **P2** - deferred research;
- **P3** - writer/export work blocked by earlier evidence;
- checked items are validated baselines and should remain regression-tested.

## Validated baseline

- [x] Inventory all 3,121 parsed character candidates and classify animation
  linkage.
- [x] Parse 49 unique strict character-animation payloads and reject the 18
  unsupported payloads explicitly.
- [x] Import no, representative, selected, or all source clips as Blender
  Actions.
- [x] Save and reopen all 162 clips of the selected 75-bone validation target.
- [x] Import package-backed character meshes, armatures, weights, materials,
  terrain, static props, navigation, camera-state previews, and diagnostic map
  grids.
- [x] Build, validate, and isolated-install Blender extension `0.14.0`.
- [x] Keep all importers read-only; no native writer or export operator is
  registered.

## P0 - Make the research baseline reproducible

### Corpus reports

- [x] Add a pure-Python character/animation corpus-report command that emits
  only aggregate counts, hashes, profiles, and stable rejection reasons.
- [x] Make the report cover candidate linkage, shared animation members,
  unreferenced `.ba` members, bone/clip/key totals, fixed-field padding, and
  unsupported profile counts.
- [x] Add a machine-readable snapshot of non-retail aggregate results so a
  parser change produces a reviewable before/after diff.
- [x] Add focused synthetic fixtures for every stable character-animation
  rejection category currently reported by the private corpus.

**Done when:** one documented command reproduces the `0.14.0` corpus summary,
and any count or classification change fails visibly rather than depending on
an ad hoc local script.

**Evidence:** `python -B tools\character_corpus_report.py '<owned-packed-resource-root>' --check docs\snapshots\character-animation-0.14.0.json`
matched twice with byte-identical 103-byte JSON (SHA-256
`3b0a36d794e247105482c80952a14a90626630af5b6d6ad23b338f1d2999c02b`).
The version-1 snapshot's own SHA-256 is
`dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`;
the [format notes](docs/FORMATS.md) enumerate the synthetic rejection matrix
and distinct unique-payload/member-occurrence counts.

### Documentation and repository alignment

- [x] Correct the recomp repository's `docs/BLENDER-MODDING.md` status section,
  which previously said the Blender project had no parser or importer.
- [x] Keep the recomp document authoritative for repository boundaries,
  staging, receipts, writer gates, and content rules.
- [x] Add a lightweight documentation consistency check for local links,
  shipped-document links, current extension version, operator count, and
  read-only/export claims.
- [x] Keep release ZIP files local-only and do not commit `dist/`.
- [ ] Make any future private GitHub-release publication decision separately;
  the current local-only policy prohibits uploads and release attachments.

**Done when:** both repositories describe the same implemented baseline and no
document claims exporter/stager integration that does not exist.

The current policy is decided, but no ZIP publication is authorized. The
earlier closeout used recomp
`74897d56dfc9ed853a752a4ffd853040d63526a4`; the original snapshot comparison
used `62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`. This integration lane began
from clean base revisions add-on `fd27105854501f2edd701c71f01a9578b78a53bd`
and recomp `bc062b2b7b148ae5f53cf14bfc69464f1ada2d37`; current changes were
validated on top, not included in those hashes. Release provenance still
requires clean pinned inputs.

### Continuous integration

- [x] Add CI for pure-Python unit tests, compilation, manifest validation, and
  archive-content checks.
- [x] Keep Blender 5.2.2 background/save/reopen validation as a pinned local
  release gate unless a trustworthy matching CI runtime is available.
- [ ] Document the exact local release command sequence and expected outputs.
- [x] Verify the configured workflow on a hosted push.
- [ ] Run the `0.14.1` Blender 5.2.2 source/save-reopen, Blender-built ZIP,
  and isolated-install **release** gates against clean pinned inputs.

**Done when:** ordinary codec regressions are caught on every push and the
Blender-specific release gate remains explicit.

**Partial:** the workflow definition and synthetic Python/packaging checks
are verified locally. The [hosted push run 41683738344](https://github.com/Tzeentchnet/N3_Blender/actions/runs/41683738344)
for commit `fd27105854501f2edd701c71f01a9578b78a53bd` succeeded on
`ubuntu-24.04` and `windows-2022`, running 316 tests per job with zero
uploaded artifacts. It does not validate subsequent changes. The release guide
documents the available commands and expected results while deliberately
blocking the full sequence until the remaining applicable format-corpus scope
and acceptance criteria exist. The latest local lane passed 456 tests per
Python interpreter; a Blender 5.2.2 synthetic source/save-reopen smoke also
passed, but no `0.14.1` Blender-built release ZIP or isolated install is
claimed. The current manifest has 44 explicit paths and 45 archive files
including the implicit manifest.

## P0 - Animation runtime semantics

### Track mode 2 and source timing

- [ ] Trace the runtime `.ba` loader and evaluator in the recomp/generated
  code or through bounded runtime instrumentation.
- [ ] Prove the source frame rate and whether `frame_count` is a duration,
  sample count, or exclusive end-frame.
- [ ] Prove mode-2 translation, rotation, and scale interpolation at
  subframes.
- [ ] Determine quaternion normalization, sign/canonicalization, and shortest
  path behavior.
- [ ] Determine the exact ordering/effect of repeated keys at one frame.
- [ ] Identify loop flags, transition metadata, first/last-frame rules, and
  clip completion behavior.
- [ ] Record evidence from more than one character and animation profile.
- [ ] Replace the `source_fps_unverified` preview hint only after the runtime
  convention is proven.
- [x] Reconcile the route-v4 provenance contract across recomp and the add-on
  analyzers while retaining explicitly unverified historical routes.
- [ ] Validate the live hook ABI and actor/instance/BA identity, then obtain
  loss-free actor-bound captures for at least two identified profiles.

**Done when:** a pure evaluator matches runtime samples for representative
static, looping, locomotion, and high-motion clips at integer and subframe
times.

**Partial:** the newer trace-v3 probes capture bounded quaternion-helper
samples and one resolver-observed resource, but no bound actor or two verified
characters. All three 30/40/60 runs stopped `identity_changed` with losses;
their residuals are not conformance. Both readers accept historical routes
without binary provenance as unverified, validate current v4 provenance
fields, and gate correlation on signal/quaternion losses and actor-generation
mismatches. Live actor-bound capture and ABI/identity evidence are still
required; see [runtime animation evidence](docs/RUNTIME-ANIMATION.md). FPS,
interpolation, duplicate-key, boundary and Blender conformance remain open.

### Root motion

- [x] Inventory root-bone translation/rotation behavior across all strict
  animation profiles.
- [ ] Distinguish locomotion displacement from ordinary body/root pose data.
- [ ] Prove whether the runtime consumes, removes, accumulates, or resets root
  motion at loop boundaries.
- [ ] Preserve original root motion in every mode.
- [ ] Add an optional Blender preview/extraction mode only after the convention
  is proven.

**Done when:** extracted and non-extracted previews reproduce the same proven
runtime world motion without losing source transforms.

**Partial:** the [root inventory](docs/ROOT-MOTION.md) covers all 49 accepted
source payloads and 565 member occurrences; the snapshot and comparison
hashes were rechecked. Resource-scoped probes have no actor/root/child matrices
or proven wraps; runtime consumption and a Blender extraction/save-reopen
comparison remain unverified. No root extraction exists.

## P0 - Animation signals and semantic linkage

### Locate and decode signal records

- [ ] Trace runtime references to the 42 AniTool signal types and their
  parameter layouts.
- [ ] Search `.ba` trailing profiles, other package members, character/state
  data, and runtime tables for bounded signal records.
- [ ] Identify record counts, offsets, byte order, frame/time field, signal
  type, parameter payload, and unknown ranges.
- [ ] Prove the exact character package, animation member, and clip-index
  linkage.
- [ ] Determine whether signal frames share the transform-track time base.
- [x] Keep the 11 trailing `.ba` payloads unsupported until their extra bytes
  are decoded or explicitly separated from animation signals.

**Done when:** at least two independent characters expose matching parsed
signal records whose runtime effects occur on the predicted clips and frames.

**Partial:** 85 AS payloads, 4,300 groups and 18,477 bounded records are
characterized; 86 same-family BA/AS/INFO triples remain heuristics. Two
foreground-unowned probes observed zero selection, dispatch and effects. The
[signal evidence](docs/FORMATS.md#animation-types-signals-and-notify-status)
still needs resolver/actor/row/dispatch/effect correlation for two characters.
The 11 trailing and seven inverse-bind profiles remain unsupported.

### Blender representation

- [x] Define typed pure-Python AS-101 and INFO-100 records without `bpy`.
- [x] Add malformed/bounds tests and redistributable synthetic fixtures.
- [x] Preserve unknown signal parameters, opaque ranges, source offsets/hashes,
  and source bytes in memory without adding a writer.
- [ ] Add neutrally named timeline markers only for proven records.
- [ ] Map signal types to descriptive marker metadata without triggering
  sounds, particles, damage, weapons, or other gameplay behavior in Blender.
- [ ] Keep `n3.animation.notify_markers_assigned = false` for profiles without
  proven signal linkage.

**Done when:** marker count, frame, type, parameters, and source identity match
the parsed records exactly and survive save/reopen.

**Blocked:** no record has the required runtime linkage, so no notify markers
are created; marker count/metadata and Blender save/reopen are not validated.

### Clip names and animation types

- [ ] Locate the runtime mapping between the 27 animation types, animation
  indices, and source clip indices.
- [ ] Determine whether names/types vary by character, loadout, or state.
- [ ] Retain `Clip_###` labels until the mapping is deterministic and
  ambiguity-safe.
- [ ] Store recovered semantic labels as metadata separately from stable source
  indices.

**Done when:** known runtime state changes select the predicted package member
and clip index across multiple characters.

**Partial:** generated code has a conditional same-row selection path, but no
live actor or winning BA/AS/INFO members are bound. `Clip_###` remains the
neutral index label; runtime semantic names are unknown.

## P0 - Multi-character deformation validation

- [x] Define a hash-identified validation matrix covering six eligible
  animation/model pairs, different bone counts and palette layouts; retain
  shared-member rejections rather than silently promoting them.
- [ ] Include an eligible shared `.ba` deformation case if a separately
  supported model profile becomes available.
- [ ] Compare rest pose, first/last frames, loop boundaries, and clips with
  large rotations/translations from multiple viewpoints.
- [x] Measure the private Blender bone maximum and per-bone RMS preview
  regression thresholds for all six pairs and 54 samples.
- [ ] Apply metre-based vertex thresholds only after scale and units are
  independently justified; complete visual/runtime validation separately.
- [ ] Confirm Action switching does not retain transforms from the previous
  clip.
- [ ] Validate repeated-frame keys visually after runtime semantics are known.
- [ ] Keep missing bones, non-invertible binds, unsupported track modes, and
  malformed keys as explicit failures.
- [ ] Revisit the seven non-orthonormal-bind payloads only with a separately
  proven matrix profile.

**Done when:** the named character matrix remains undistorted across
representative clips and save/reopen, with reproducible numeric checks.

**Partial:** six eligible pairs cover 71 candidate occurrences. A private
Blender 5.2.2 run measured all 54 selected samples and passed the bone preview
thresholds, but vertex thresholds, metre approval and release approval are
false. Synthetic Action-switch/save-reopen smoke passed; it is not private
visual or runtime acceptance. Exact per-profile residuals and remaining gates
are in the [deformation matrix](docs/ROADMAP.md#a4-multi-character-deformation-validation).

## P0 - Attachment evidence and import

### Attachment inventory

- [x] Inventory indexed animation bones and model palettes for the selected
  paired corpus, retaining weighted/unweighted and ambiguous occurrences
  without assigning helper or socket semantics.
- [x] Record repeated bone and asset candidates without assigning socket
  semantics from names alone.
- [x] Inventory the selected weapon pair, character `.bin` companions,
  descriptors, effects and available initialization-table occurrences; keep
  unscanned scopes explicit.
- [ ] Find explicit character/loadout-to-attachment asset relationships.
- [ ] Recover socket/bone identifiers and attachment-local transforms from
  format or runtime evidence.
- [x] Classify ambiguous or unresolved relationships without parenting.

**Done when:** at least one attachment relationship includes a proven source
asset, character/loadout, socket, and local transform.

**Partial:** [attachment evidence](docs/ATTACHMENT-EVIDENCE.md) records 44
item-to-weapon candidates, not equipped relationships. Controlled actor,
loadout, winning member, socket and synchronized transform evidence is missing.

### Attachment asset graph

- [x] Reuse ambiguity-safe `.skin -> .bm -> .36t` resolution for weapons and
  accessories.
- [x] Preserve package/member occurrence locators, hashes, format profiles, material
  limitations, and unresolved dependencies.
- [x] Keep diagnostic assets in separate Blender collections; do not join them to
  the character mesh.
- [x] Add a detached diagnostic preview when asset resolution succeeds but
  socket evidence does not.

**Done when:** supported attachments import independently with complete source
identity and no fabricated rigging.

**Partial:** occurrence inventory v2 and the detached preview retain explicit
archive/member identities and dependency alternatives. The synthetic Blender
preview, Action-switch and save/reopen smoke passed without parenting; it does
not validate an equipped asset, socket or attachment transform. Missing or
ambiguous textures require an explicitly requested untextured diagnostic.

### Bone binding and animated validation

- [ ] Add bone parenting or constraints only when both socket and local
  transform are evidence-backed.
- [ ] Test rest pose, first/last frames, loops, and large hand/body motion.
- [ ] Check for drift, mirroring, axis, scale, and basis errors.
- [ ] Validate more than one character or loadout.
- [ ] Save/reopen collections, parent bones, constraints, transforms, and
  source metadata.

**Done when:** one proven attachment on at least two character/loadout cases
follows animation correctly through a save/reopen cycle.

**Blocked:** no proven socket/local transform or controlled second
character/loadout exists; no parenting or constraint has been assigned.

## P1 - Unsupported character and animation profiles

- [ ] Classify the 11 unique `.ba` trailing-data profiles by structure and
  relationship to the base tracks.
- [ ] Classify the seven non-orthonormal-bind payloads without weakening the
  strict affine profile.
- [ ] Investigate the 115 unsupported marker-2 `.bm` headers, 21 unsupported
  mesh records, and 21 weight streams without bone indices.
- [ ] Keep marker-1 models on the static path unless skeletal evidence proves
  otherwise.
- [ ] Add a new named profile only when its complete corpus and Blender
  deformation gate pass.

**Done when:** each rejected profile either has a bounded reader with its own
tests or retains a stable documented rejection reason.

## P1 - Models, materials, and textures

- [ ] Prove orientation, scale, normals, UVs, and transforms with
  representative Fx, Prop, Sky, root, and character in-game references.
- [ ] Decode remaining `.skin` secondary material structures and effect
  semantics.
- [ ] Determine cubemap, volume, array, mip, color-space, and alpha behavior.
- [ ] Recover tangent/binormal data where required by verified shaders.
- [ ] Investigate morph targets and dynamic character `.bin` companions.
- [ ] Keep preview shaders clearly separated from verified runtime material
  behavior.

**Done when:** representative Blender renders agree with captured runtime
presentation within documented limits and all corpus readers still pass.

## P2 - Deferred map and level research

These tasks remain deferred unless they fix a regression, unblock animation or
attachments, or gain new structural/runtime evidence.

- [ ] Decode `.BSMAP` sections 4, 7-14, and 18.
- [ ] Determine section 17 beyond its terrain-height cross-check.
- [ ] Prove terrain blend equations, detail UV frequency, and DXT3 alpha roles.
- [ ] Prove section-5 yaw/scale, special-Y, spatial quantization, parent/link,
  and trailing-event semantics.
- [ ] Decode `.NAV` face flags and trailing integer pairs.
- [ ] Prove the relationship among `.NAV`, section 6, collision, and
  walkability.
- [ ] Determine `PROPATTR.BSATTR` orientation, values `0/1/2/5`, and its
  unassigned integer.
- [ ] Recover all six `.CAM` category grammars, timing, lens axis, and
  unassigned scalar meanings.
- [ ] Add semantic readers for `.set`, `.earth`, and `.mete`.
- [ ] Recover dynamic objects, effects, events, and other non-static level
  relationships.

## P3 - Constrained writers and mod handoff

No task in this section permits an export operator before every prerequisite
for its named profile passes.

### Static loose-asset writer first

- [ ] Select the smallest fully understood static `.bm`/`.skin` profile.
- [ ] Define typed serialization independent from Blender UI code.
- [ ] Preserve or explicitly block every unknown range and dependency change.
- [ ] Prove byte-identical unedited round trips across the complete named
  corpus.
- [ ] Reparse edited synthetic and private outputs and validate all
  count/range invariants.
- [ ] Reject unsupported topology, attributes, material edits, and limits
  before writing.
- [ ] Write atomically only beneath `mods/<id>/files/data/`.

### Animation writer prerequisites

- [ ] Complete timing, interpolation, duplicate-key, loop, root-motion, clip
  linkage, and signal tasks above.
- [ ] Define fixed-field padding and all 30 bind-metadata preservation rules.
- [ ] Decide how absent/constant channels and quaternion signs round-trip
  without source normalization.
- [ ] Prove byte-identical unedited round trips across all 49 unique strict
  `.ba` payloads.
- [ ] Keep trailing and non-orthonormal profiles blocked until separately
  supported.
- [ ] Validate edited output in an isolated in-game route before exposing a
  writer.

### Receipt, staging, and runtime validation

- [ ] Emit deterministic `n3-blender-export.json` receipts beside `mod.toml`
  using the recomp's version-1 schema.
- [ ] Record exact target identity, producer versions, profiles, source/output
  paths and hashes, capabilities, preservation policy, validation, and
  limitations.
- [ ] Run `tools/mods.py validate` and `tools/mods.py stage --replace`.
- [ ] Verify staged manifests/hashes and launch with isolated user/cache roots.
- [ ] Compare an unmodified export against the original route before testing
  edits.
- [ ] Coordinate any future receipt consumer with the recomp repository; the
  current stager deliberately ignores the optional receipt.

### Package writing

- [ ] Do not begin until alignment, compression, duplicate behavior,
  metadata/checksums, and deterministic reconstruction are proven.
- [ ] Evaluate whether a runtime overlay is safer than `.pak` repacking.

## Ongoing release checklist

- [ ] Keep pure codecs independent from `bpy`.
- [ ] Add synthetic malformed fixtures for every new boundary and failure.
- [ ] Use private retail assets only as local fixtures; never commit payloads
  or decoded chunks.
- [ ] Preserve source hashes, paths, profile versions, and unknown data.
- [ ] Label evidence as observed, inferred, preview-only, or unknown.
- [ ] Run focused unit tests, full Python tests, compilation, Blender
  background save/reopen, corpus validation, source/archive validation, and
  isolated installation as applicable.
- [ ] Update `README.md`, `docs/FORMATS.md`, `docs/ROADMAP.md`, this checklist,
  and the extension version for each release.
- [ ] Confirm no export operator is registered unless a named writer profile
  has passed every documented gate.
