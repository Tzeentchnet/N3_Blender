# Attachment binding evidence

## Result and scope

**Outcome: unresolved.** The owned corpus yields reproducible item-to-weapon
*candidates*, but the available runtime observations do not identify an
equipped weapon instance, a character's winning package member, a socket, or
the corresponding transforms. No local transform was measured from the
game, and no attachment, parenting, constraint, socket meaning, or loadout
relationship is proven. Imports remain detached.

This is a completed research/blocker record, not a passed attachment milestone.
The source-only `tools\attachment_binding_report.py` uses the occurrence-based
attachment graph and bounded, in-memory package/table readers. Its
`complete` flag covers only the selected corpus discovery and classification;
it is not a complete format, release, visual, or runtime gate. It discovers
character resource/texture pairs by filename, but reads only the character
resource members needed by these candidate searches.

The report emits source hashes, archive/member occurrence identities,
zero-based row/member ordinals, labels, counts, and calculated metrics.
It does not emit original asset names, host paths, raw table strings, retail
bytes, or matrices. It never writes an asset or changes a Blender scene.
No private-derived snapshot is needed to reproduce this record.

## Corpus observations

**Observed, source profile:** 36 character package pairs were discovered.
The selected initialization archive contains 200 item rows, 100 character
rows, and seven hero rows. Source SHA-256 identities, without member names
or host paths, are:

| Source | Archive SHA-256 | Member index | Member SHA-256 |
| --- | --- | ---: | --- |
| `ITEMTABLE.SOX` | `9ac0e458e47d917e96a99d02fa96e05dfb842060dad55f99c5f3944dbc2cfc5a` | 61 | `3421582f9f571046cc0c6eeaeb20137dd13d82e88aa51cac169c8cde0958256f` |
| `CHARDATA.SOX` | same | 0 | `98997a8317e2d2845cac3105ddcc8102248a67b8ae445b6f3f48fe9dd87b3bb0` |
| `HEROTABLE.SOX` | same | 8 | `165ac0a42c4b4d537971e7ff7d20bbfc4c370b5cd9ba45f6c233d7f60ef2aa88` |
| Selected weapon resource archive | `876ad3f23d96956398543e0ff0acbd78035151ca4b3c67a2071a5865fc39b4f2` | — | — |

The weapon archive has 114 model and 114 descriptor members. The paired
weapon graph has 908 nodes, 1,517 edges, and 788 dependencies. Of the latter,
113 descriptor-to-model references resolve, 498 texture references resolve
after an **inferred** suffix substitution, and 177 effect references are
missing in the selected lookup scope. One descriptor is rejected by the
current parser. A missing effect in this scope is not proof that the game
lacks that effect, and a resolved reference is not proof of correct rendering.

**Inferred, name-based candidates:** `ItemSkin`, with an inferred `.skin`
suffix and case-insensitive lookup, resolves to one explicit descriptor
occurrence for 44 item rows; 156 have no match in this weapon archive. All
44 matching rows have observed `ItemType` value 7. That correlation does
not establish what the numeric type means, actual equipment, or that the
other rows have no assets elsewhere. All 44 matched descriptors pass the
current descriptor parser and have resolved model references. Those
descriptor-to-model references are recorded separately as **observed source
records**, not as evidence that the corresponding game instance was equipped.

For each matched row the report retains **all seven** hero-row alternatives.
Treating the numeric `Hero` field as a zero-based `HEROTABLE` position is
only one explicitly labeled hypothesis, not a selected or verified mapping.
Under that hypothesis the candidate counts by hero-row ordinal are
8, 8, 7, 7, 7, 0, and 7 respectively. The report also joins hero and
character table rows by case-insensitive string equality, retaining duplicate
matches. Equality is **name-match evidence**, not a runtime identity.

Character descriptor candidates use an exact stem or a decimal-suffix
heuristic. Animation candidates use the basename of a table reference.
Every matching package/member occurrence is retained, including copies
with equal payload hashes. A descriptor and animation in the same archive
are not thereby proven to belong to the same runtime character. These
heuristics do not claim to enumerate every possible part, variant, or
loader rule.

### Two bounded candidates for a future experiment

Indices below are zero-based, relative to the source hashes above. They are
structural identities, not names or selected runtime loadouts.

| Candidate | Item row | Weapon descriptor member | Referenced model member | Zero-based hero-row hypothesis | Character-package alternatives under that hypothesis |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 70 | 131 | 130 | 0 | 21 |
| B | 62 | 115 | 114 | 1 | 21 |

Both descriptors have a resolved model reference. A has six and B five
resolved texture-reference occurrences under the inferred texture suffix
rule; each has two effect references unresolved in this graph's scope.
Both retain all seven possible hero rows, not just the ordinal hypothesis
shown. Neither candidate has a proven actor, equipped item, package winner,
bone/socket, instance lifetime, or local transform. In particular, A and B
are *proposed* first and second cases, not two completed controlled captures.

## Runtime observation and exact blockers

**Observed, four existing animation-v2 captures:** all are resource-scoped;
one selected resource shut down normally with 64 stored queue samples,
64 stored evaluator samples, and 163,275 counted pose-output calls. Another
selected resource stopped on an invalid mapping after five queue samples;
the other two did not select a resource. None contains controller samples.
The successful capture's separately produced recomp aggregate has SHA-256
`9812d435178f029eb9179f2ff0e12314a8c20ee46a92b646e9ee95e2e5e46302`.
The report summarizes trace schemas and does **not** independently revalidate
their route, executable provenance, or that posted inputs were consumed.

The existing probe counts a validated pose-output matrix span; it does not
read or serialize matrix contents. Resource scope does not bind an actor.
Even an animation clip/time observation is not synchronized to a proven
attachment and bone world matrix. Specifically missing are:

1. the winning character archive occurrence and internal descriptor member,
   plus the character-table occurrence and row;
2. the equipped item row, item-table occurrence, and selected loadout;
3. the winning weapon archive occurrence and both descriptor and model
   member identities, including duplicate alternatives;
4. actor and attachment instance identifiers, generation, creation,
   resolution to those members, continuous sampling, and destruction;
5. the candidate bone/socket ordinal and its exact skeleton/animation member;
6. synchronized actor-world, bone/socket-world, and attachment-world
   transforms, including clip index and phase at each sample;
7. the model-record pivot and whether the observed attachment transform
   includes it; and
8. vector/layout, shared basis, handedness, axes, units, state identifier,
   state offset, and an observed control-slot state.

The runner can select an animation actor address or the first resource and
can post bounded Start/A inputs. It cannot select or verify the requested
character and item/loadout, equip or unequip a weapon, identify a weapon
instance, or supply these matrices. Consequently another run of the
unchanged runner would not produce the requested controlled comparison;
no new gameplay capture was claimed. A responsive window or posted keys
would not establish the desired game state.

## Residual method and synthetic checks

For a synchronized column-vector observation, let `W` be actor world,
`B` bone/socket world, `A` the observed attachment world, `P` the
model-record pivot, and `S` a separately observed bone-local state offset.
For instance-space `A`, use `A_instance = A`; for model-record-space `A`,
use `A_instance = A @ inverse(P)`. At every sample:

```text
raw local             R = inverse(B) @ A_instance
state-normalized      L = inverse(S) @ R
actor-factorized      R = inverse(inverse(W) @ B) @ (inverse(W) @ A_instance)
world reconstruction  A_predicted = B @ S @ L_reference [@ P]
```

The last pivot factor is used only for model-record-space observations.
The input must explicitly declare matrix layout, row/column vector convention,
shared world basis, handedness, up/forward axes, units per meter, pivot
space, and state-offset space. Row-vector input is transposed once before
the column-vector calculation. A declared basis or state offset is not by
itself independent evidence of that convention. In particular, no common
basis, identity pivot, zero state offset, or actor scale is assumed when
fields are absent.

The oracle reports raw and state-normalized maximum local translation,
angular difference, absolute/relative scale difference, determinant range
and sign changes, shear, and relative Frobenius residual. It also reports
actor-factorization and world-reconstruction absolute/relative residuals,
pivot/state-offset variation, and separate actor, bone, attachment, pivot,
and state-offset determinant ranges. Nonuniform or mirrored actor transforms
are factored separately. A negative local determinant is preserved and
flagged for handedness review; a sign change is unstable. Rotation is
measured from normalized columns after a consistent first-axis parity
correction, and shear is independently gated. Two negative axes can be
indistinguishable from a rotation without additional basis evidence.
Singular, non-affine, non-finite, ambiguous, or missing declared-synchronization
inputs fail closed; actual synchronization still needs independent validation.

The provisional **research thresholds**, not game tolerances, are:

| Metric | Candidate threshold |
| --- | ---: |
| Local translation drift | at most `1e-5` m using declared units |
| Angular drift | at most `0.01` degrees |
| Relative scale drift | at most `1e-4` |
| Relative local/world residual and pivot variation | at most `1e-5` |
| Normalized-column shear | at most `1e-5` |
| Motion coverage | a rest-like sample, at least two motion samples, at least `45` degrees of bone excursion, and rotation-commutator Frobenius norm at least `0.1` |

Motion is evaluated relative to the actor, so actor movement alone does not
satisfy the gate. Large rotations about only one axis still commute and do
not satisfy the motion gate. The labels “rest-like” and “motion”, source
timing, the basis, and state-offset provenance all require independent
verification. Passing these numeric checks yields only `stable-candidate`,
never a proven binding.

**Synthetic results:** a noncommuting 90-degree fixture with varying actor
world, a nontrivial pivot, and varying state offsets produces a normalized
determinant of `1.44`; its reported translation, angular, scale, and
reconstruction drifts round below `5e-13`, while the unnormalized local
transform varies. A deliberately changed fixture reports translation drift
`2`, angular drift `25` degrees, relative scale drift `1`, determinants
`1.44`–`2.88`, and relative local residual about `0.561739`. A stable
synthetic mirrored case has determinant `-24` and is explicitly flagged.
These are synthetic test values, **not retail measurements**. All four
available retail trace residuals are `null`/unmeasured, not zero.

## Control protocol and remaining gates

The report's synthetic control evaluator requires:

- a candidate with a unique, full table/character/animation/weapon member
  occurrence identity, item and character rows, socket ordinal, actor and
  attachment generations, and ordered create/resolve/sample/destroy events;
- an independent capture of the same identified character and socket with
  either an explicitly observed empty slot or a different item and different
  weapon instance, including covered slot observations and lifecycle;
- clip/phase plus actor/bone world matrices for each control sample, and
  attachment world, pivot, state offset, and instance identity when an
  alternate weapon is present; and
- an independent second capture with a different identified character or
  loadout, itself meeting the rest-like and noncommuting-motion checks.

The tool rejects missing or ambiguous identity, absent lifecycle coverage,
missing matrices, silently reused control captures, and absence inferred only
from a missing callback. It checks full archive occurrence plus internal
member index and content hash; matching only a basename or payload hash is
insufficient. Even a synthetic suite satisfying these declarations remains
unproven until an independently validated runtime provenance and controlled
game-state observation exist.

For any later real experiment, use separately authorized, bounded runtime
instrumentation that preserves the guest calls and validates object lifetime
and synchronization. Compute residuals at the observation boundary and retain
only reviewed aggregate metrics and identity metadata. The existing recomp
animation-probe contract does not permit logging retail payload words or
raw matrices. Matrix-bearing JSON accepted by this tool's CLI is restricted
to **synthetic** fixtures; it must not be used to serialize retail transforms
even in an ignored directory. No new runtime instrumentation is implemented
here.

Still open: verified item/hero semantics and actual package resolution;
controlled equip and empty/alternate observations; actor and asset lifetime;
socket ordinal and model pivot; common basis, handedness, units, and state
offsets; source clip/phase synchronization; noncommuting motion on a second
character/loadout; visual and isolated in-game confirmation; and the later
Blender/save-reopen attachment gates. No writer or receipt/stager claim follows
from this research.

## Reproduction

From the add-on checkout, select an owned packed-resource root and explicitly
pass authorized, ignored animation-v2 captures. Placeholders are inputs, not
paths to be committed:

```powershell
python -B tools\attachment_binding_report.py '<PACKED_RESOURCE_ROOT>' `
  --trace '<IGNORED_ANIMATION_TRACE_1>' `
  --trace '<IGNORED_ANIMATION_TRACE_2>' `
  --trace '<IGNORED_ANIMATION_TRACE_3>' `
  --trace '<IGNORED_ANIMATION_TRACE_4>'
$env:TEMP = (Get-Location).Path
$env:TMP = (Get-Location).Path
$env:TMPDIR = (Get-Location).Path
python -B -m unittest -q tests.test_attachment_binding_report tests.test_attachment_graph
python -B -m unittest discover -s tests -q
python -B -m tools.check_consistency --recomp-root '<RECOMP_REPO_ROOT>'
python -B -m tools.check_manifest
```

The report can also exercise explicitly labeled synthetic observations using
`--candidate`, `--control`, and `--second` together. It emits JSON to stdout
and rejects malformed or incomplete requests without echoing their paths.
Private captures and any local report output must remain outside source control.
For the four observations summarized above, two runs were byte-identical:
524,901 bytes with SHA-256
`7b0900d6c611fc31bd9112bb4fdb7bbbf990a1198fd6c3cb6e4d5cf78f4fa057`.
This fingerprint describes that particular selected input set, not a
runtime or release approval.

At this research checkpoint, the focused attachment/report tests passed 41
tests and the then-current full pure-Python suite passed 315. Cross-repository
consistency and receipt-schema parity, manifest validation, and lint/format
checks also passed. The Python suite's operator-contract checks use mocks; no
Blender executable or new game run was used for this research.
