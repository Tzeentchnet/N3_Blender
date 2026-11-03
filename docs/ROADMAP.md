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
[the work queue](../TODO.md). This roadmap remains the evidence and acceptance
contract.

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

**Status: completed for Blender 5.2.2.**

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

### A4. Multi-character deformation validation

- Validate bind-to-pose rebasing on characters with different bone counts,
  hierarchy shapes, scale tracks, and mesh palette layouts.
- Compare rest, animated, and loop-boundary poses from multiple viewpoints.
- Retain explicit failures for missing palette bones, non-invertible binds,
  unsupported track modes, and malformed keys.

**Exit gate:** representative characters remain undistorted across rest poses
and multiple clips, with measurable matrix and skinning regressions.

## Active attachment work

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
