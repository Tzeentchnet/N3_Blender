# N3 Blender work queue

This is the actionable checklist for work after release `0.14.0`. The detailed
evidence and acceptance requirements remain in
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

- [ ] Add a pure-Python character/animation corpus-report command that emits
  only aggregate counts, hashes, profiles, and stable rejection reasons.
- [ ] Make the report cover candidate linkage, shared animation members,
  unreferenced `.ba` members, bone/clip/key totals, fixed-field padding, and
  unsupported profile counts.
- [ ] Add a machine-readable snapshot of non-retail aggregate results so a
  parser change produces a reviewable before/after diff.
- [ ] Add focused synthetic fixtures for every stable character-animation
  rejection category currently reported by the private corpus.

**Done when:** one documented command reproduces the `0.14.0` corpus summary,
and any count or classification change fails visibly rather than depending on
an ad hoc local script.

### Documentation and repository alignment

- [ ] Update the recomp repository's `docs/BLENDER-MODDING.md` status section;
  it still says the Blender project has no parser or importer.
- [ ] Keep the recomp document authoritative for repository boundaries,
  staging, receipts, writer gates, and content rules.
- [ ] Add a lightweight documentation consistency check for local links,
  current extension version, operator count, and read-only/export claims.
- [ ] Decide whether release ZIP files should remain local-only or be attached
  to private GitHub releases; do not commit `dist/`.

**Done when:** both repositories describe the same implemented baseline and no
document claims exporter/stager integration that does not exist.

### Continuous integration

- [ ] Add CI for pure-Python unit tests, compilation, manifest validation, and
  archive-content checks.
- [ ] Keep Blender 5.2.2 background/save/reopen validation as a pinned local
  release gate unless a trustworthy matching CI runtime is available.
- [ ] Document the exact local release command sequence and expected outputs.

**Done when:** ordinary codec regressions are caught on every push and the
Blender-specific release gate remains explicit.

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

**Done when:** a pure evaluator matches runtime samples for representative
static, looping, locomotion, and high-motion clips at integer and subframe
times.

### Root motion

- [ ] Inventory root-bone translation/rotation behavior across all strict
  animation profiles.
- [ ] Distinguish locomotion displacement from ordinary body/root pose data.
- [ ] Prove whether the runtime consumes, removes, accumulates, or resets root
  motion at loop boundaries.
- [ ] Preserve original root motion in every mode.
- [ ] Add an optional Blender preview/extraction mode only after the convention
  is proven.

**Done when:** extracted and non-extracted previews reproduce the same proven
runtime world motion without losing source transforms.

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
- [ ] Keep the 11 trailing `.ba` payloads unsupported until their extra bytes
  are decoded or explicitly separated from animation signals.

**Done when:** at least two independent characters expose matching parsed
signal records whose runtime effects occur on the predicted clips and frames.

### Blender representation

- [ ] Define typed pure-Python signal records without depending on `bpy`.
- [ ] Add malformed/bounds tests and redistributable synthetic fixtures.
- [ ] Preserve unknown signal parameters and source offsets/hashes.
- [ ] Add neutrally named timeline markers only for proven records.
- [ ] Map signal types to descriptive marker metadata without triggering
  sounds, particles, damage, weapons, or other gameplay behavior in Blender.
- [ ] Keep `n3.animation.notify_markers_assigned = false` for profiles without
  proven signal linkage.

**Done when:** marker count, frame, type, parameters, and source identity match
the parsed records exactly and survive save/reopen.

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

## P0 - Multi-character deformation validation

- [ ] Select a named validation matrix covering different bone counts,
  hierarchy shapes, helper bones, mesh palette layouts, and shared `.ba`
  profiles.
- [ ] Compare rest pose, first/last frames, loop boundaries, and clips with
  large rotations/translations from multiple viewpoints.
- [ ] Add measurable bind, pose, palette, and skinning error thresholds to the
  private Blender validation.
- [ ] Confirm Action switching does not retain transforms from the previous
  clip.
- [ ] Validate repeated-frame keys visually after runtime semantics are known.
- [ ] Keep missing bones, non-invertible binds, unsupported track modes, and
  malformed keys as explicit failures.
- [ ] Revisit the seven non-orthonormal-bind payloads only with a separately
  proven matrix profile.

**Done when:** the named character matrix remains undistorted across
representative clips and save/reopen, with reproducible numeric checks.

## P0 - Attachment evidence and import

### Attachment inventory

- [ ] Inventory deforming and non-deforming/helper bone names across all
  validated character profiles.
- [ ] Record repeated candidates such as weapon/helper bones without assigning
  socket semantics from names alone.
- [ ] Inventory `res_weapons.pak`, `tex_weapons.pak`, character `.bin`
  companions, descriptors, effects, and loadout/state tables.
- [ ] Find explicit character/loadout-to-attachment asset relationships.
- [ ] Recover socket/bone identifiers and attachment-local transforms from
  format or runtime evidence.
- [ ] Classify ambiguous or unresolved relationships without parenting.

**Done when:** at least one attachment relationship includes a proven source
asset, character/loadout, socket, and local transform.

### Attachment asset graph

- [ ] Reuse ambiguity-safe `.skin -> .bm -> .36t` resolution for weapons and
  accessories.
- [ ] Preserve package/member paths, hashes, format profiles, material
  limitations, and unresolved dependencies.
- [ ] Keep attachments in separate Blender collections; do not join them to
  the character mesh.
- [ ] Add a detached diagnostic preview when asset resolution succeeds but
  socket evidence does not.

**Done when:** supported attachments import independently with complete source
identity and no fabricated rigging.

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
