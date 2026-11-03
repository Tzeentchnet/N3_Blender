# Root-motion evidence and remaining runtime gate

## Scope and evidence labels

**Observed, source structure:** the read-only inventory below covers every
strictly accepted animation member in the discovered character-package
pairs, including members with no descriptor/model link. It measures the
tracks of every parentless bone under the existing `bind-composition-v1`
hierarchy profile. It does not interpret bone names, identify a locomotion
axis, assign clip names, or classify a motion as gameplay movement. A
parentless source bone is not by itself proof of a runtime actor root.

**Observed, bounded runtime:** instrumentation records controller, queue and
evaluation metadata and counts validated pose-output spans. It does **not**
record actor/root/child pose matrices. Later opt-in quaternion-helper samples
do not supply those synchronized transforms. A resource-scoped capture does
not bind an actor. The captures therefore cannot distinguish consumption,
removal, accumulation, or reset, even when source key tracks move. No
root-motion extraction, root-motion save/reopen comparison, visual check,
in-game acceptance, native writer, or mod-staging claim follows from this
report. The separate private Blender deformation preview is not a root-motion
consumption test.

**Hypothesis:** the matrix models below are transparent algebraic test cases,
not inferred engine behavior. All comparisons retain separate actor,
root-local, root-global and child-global observables; none assigns semantics
to a component or assumes a unit conversion.

## Reproducible, sanitized source inventory

`tools\root_motion_report.py` uses the project's strict animation parser,
reads package members in memory, and writes nothing. It emits only hashes,
counts and aggregate distributions, never asset/member/bone names, host paths,
individual keys, matrices, or retail bytes. The local aggregate snapshot is
`docs\snapshots\root-motion-v1.json`:

| Property | Result |
| --- | ---: |
| Schema | `n3.root-motion-inventory`, version 1 |
| Complete discovery and classification | yes |
| Snapshot size | 458,759 bytes |
| Snapshot SHA-256 | `9335eeecb6416167979dbfcf21bc1ed441ee466a4b696496e491ebf5822a090b` |
| Occurrence multiset SHA-256 | `f25f4c8b04f3dac074e5e3e1b8edcc42926459ffa6fcbf23e3e45e420abe4949` |

Recheck it against the authorized, locally owned extraction:

```powershell
python -B tools\root_motion_report.py '<owned-corpus-root>' --check docs\snapshots\root-motion-v1.json
```

In the integration validation on top of the base revisions, two comparisons were
byte-identical: 90 bytes, SHA-256
`cd702e8b3325f8237632b57b1daadbce9537ea2c278acbb803febc428a14409e`,
with schema `n3.root-motion-snapshot-comparison`, version 1 and status
`match`. The snapshot and occurrence-multiset hashes above remain unchanged;
all 67 unique payloads and 685 occurrences retain the classifications below.
Without `--check`, the tool
emits the complete deterministic aggregate on standard output. The report
does not write or modify the extraction. Its discovery and completeness
status cover the selected character package pairs and strict animation
classification, not a release, writer, or in-game gate.

The occurrence identity is a domain-separated SHA-256 over sorted resource
archive hashes, member indices and animation hashes, with duplicate records
retained; no archive/member identifiers are published individually. Each
profile has its complete animation SHA-256 and a separate domain-separated
SHA-256 of parentless indices, defaults and ordered indexed root keys encoded
as big-endian float64. This is a digest only, not a byte fixture or writer.
Distributions serialize to 12 significant decimal digits; numerical runtime
or platform differences should be investigated as snapshot drift.

### Population and root-channel coverage

The same input has 36 discovered pairs and 685 `.ba` member occurrences.
All 67 unique payloads were classified: 49 accepted, 11 with trailing data,
and seven outside the strict inverse-bind profile. Their occurrences are
565, 57, and 63 respectively. There were no missing or ambiguous pairs,
skipped links, scan errors, package failures, analysis failures, or
unclassified payloads. The 18 rejected unique payloads are **not** part of
the root measurements below.

| Measurement | 49 unique payloads | 565 member occurrences |
| --- | ---: | ---: |
| Parentless bones | 49 | 565 |
| Root/clip tracks | 2,349 | 30,322 |
| Root frame slots | 147,179 | 1,832,960 |
| Translation keys | 77,820 | 1,007,015 |
| Rotation keys | 74,319 | 961,252 |
| Scale keys | 0 | 0 |
| Tracks without translation keys | 118 | 1,390 |
| Tracks without rotation keys | 128 | 1,512 |
| Translation tracks with measured variation | 2,087 | 27,075 |
| Rotation tracks with measured variation | 1,778 | 22,729 |
| Adjacent repeated translation-frame pairs | 0 | 0 |
| Adjacent repeated rotation-frame pairs | 86 | 1,098 |

There is exactly one parentless bone per accepted profile here. Counts of
occurrences weight an identical payload once per package member; they are
not counts of characters or runtime actors. Rotation's 86 repeated-frame
pairs occupy 86 track/frame groups; all are exactly equal in stored XYZW
components, including the 1,098 occurrence-weighted pairs. That does not
establish repeated-key behavior for other tracks or unsupported profiles.
No accepted root quaternion is zero length; stored quaternion norm ranges
from `0.999999940423` to `1.00000006239`.

The component ranges of the 77,820 unique-profile translation keys are
`[-969.540283203, 903.979858398]`,
`[-184.228652954, 741.921081543]`, and
`[-811.967651367, 2020.41210938]` for components 0, 1, and 2. They are
source units with no inferred axis or scale. The full snapshot also gives
root default, signed component, quaternion and occurrence-weighted ranges.
Variation means an adjacent authored key differs by more than `1e-6` source
units for translation, `1e-6` in scale-factor components, or `1e-6` radians
for rotation. Rotation
distance is the shortest mathematical angle between normalized nonzero XYZW
quaternions, sign invariant. It is not a claim that the runtime normalizes
or interpolates in that way. Adjacent path lengths include repeated-frame
keys and do not interpolate between them.

### Candidate endpoint deltas, not proven loops

An eligible boundary pair has its **first listed** key at frame 0 and its
**last listed** key at `frame_count - 1`. The deltas below compare those
two authored values only. They are useful candidate loop-endpoint
measurements, but do not prove that the clip loops, that either key is the
runtime boundary sample, or which duplicate wins. A track with no keys is
not treated as a measured zero-delta track.

| Boundary-key measurement | Unique profiles | Member occurrences |
| --- | ---: | ---: |
| Translation tracks with both boundary keys | 2,231 | 28,932 |
| Translation delta above `1e-6` | 1,594 | 21,298 |
| Translation delta min / mean / RMS / max, source units | 0 / 102.684800616 / 210.461320038 / 2020.54287986 | 0 / 105.822754367 / 210.940407432 / 2020.54287986 |
| Rotation tracks with both boundary keys | 2,221 | 28,810 |
| Rotation delta above `1e-6` radians | 1,168 | 15,765 |
| Rotation delta min / mean / RMS / max, radians | 0 / 0.545689834119 / 0.942346729371 / 3.12839958099 | 0 / 0.584517117401 / 0.974074674084 / 3.12839958099 |
| Adjacent repeated rotation keys at a boundary | 86 | 1,098 |

For unique profiles, the maximum authored translation path length is
`12690.7427644` source units and the maximum summed shortest-arc rotation
path is `47.7119328966` radians. Neither path establishes a velocity,
duration, world direction, or game motion.

Profiles are clustered only by the presence of measurable root-channel
variation and any repeated root frame:

| Translation / rotation cluster | Repeated frame keys | Unique profiles | Occurrences |
| --- | --- | ---: | ---: |
| Keyed, no measured variation / keyed, no measured variation | no | 2 | 28 |
| Varying / varying | no | 31 | 362 |
| Varying / varying | yes | 16 | 175 |

The snapshot provides the anonymous SHA-256 membership and per-profile
statistics behind each cluster. A `keyed, no measured variation` label
means only that the measured source segments did not exceed the stated
tolerance; it is not an in-place-gameplay determination.

## Competing transform models and residuals

For these experiments only, vectors multiply on the left. Let `S` be a
source root local matrix, `S0` its explicitly chosen reference, `C` a child
local matrix, `P` an intervening parent/object-space transform, and `B` an
independently observed actor base before any root transfer. The unextracted
child world is `C S P B`. With `D = inverse(S0) S`, the neutral-root actor
candidate is `B' = inverse(P) D P B`; then `C S0 P B' = C S P B`.
This identity is an algebraic reconstruction, not evidence that the game
uses either factorization. `P`, `B`, basis, orientation, and reference must
be measured rather than guessed.

The testable candidates in the tool are:

| Candidate | Root local | Actor world under the stated assumptions |
| --- | --- | --- |
| Retain | `S` | `B` |
| Remove without transfer | `S0` | `B` |
| Consume/transfer within a cycle | `S0` | `inverse(P) D P B` |
| Accumulate across `n` proven wraps | `S0` | `inverse(P) D A^n P B` |
| Accumulate, alternative order | `S0` | `inverse(P) A^n D P B` |
| Reset on each wrap | `S0` | `inverse(P) D P B` |
| Double-application diagnostic | `S` | `inverse(P) D P B` |

Here `A = inverse(S0) S_end` and `S_end` must be the **actual**
pre-wrap endpoint. Both accumulation orders preserve the boundary in the
simple repeated-clip setup, but can differ inside later cycles when
transforms do not commute. The consume and reset rows are intentionally
identical within a cycle; reset is the explicit no-carry wrap policy. A
single zero residual or an in-place source cannot establish which model the
runtime uses. Transitions, changing parents/base transforms, external actor
movement, blending, nonuniform scale, and endpoint conventions require
additional explicit models and measurements.

For each observable, `residual_metrics` reports maximum absolute error over
16 matrix components, component RMS over all 16 components and samples,
maximum/RMS Euclidean distance of the translation row in source units, and
maximum/RMS rotation geodesic in radians when **every** compared 3x3 matrix
is a proper orthonormal rotation. Rotation residual is `null` otherwise.
Matrix components mix dimensional and dimensionless quantities. Missing
observations remain `null`, never zero or an inferred pass.

Independent synthetic, hand-specified tests establish the following oracle
behavior, not engine behavior:

- A translating source reconstructed by retain and consume has zero
  child-world residual for both; observed actor and root locals separate
  them by three source units. Double application has a three-unit
  child-world error.
- With a nonidentity, noncommuting root rotation, parent and actor object,
  the exact reconstructed child world agrees with a separately specified
  matrix. Double application produces a three-unit positional residual and
  a `pi/2`-radian rotational residual.
- With an in-place root and moving child, all displayed hypotheses have zero
  residual; the observation is deliberately non-identifying.
- In a synthetic clip switch with different root references, using the old
  base unmodified creates a three-unit child-world discontinuity; an
  explicitly supplied actor rebase reconstructs continuity. This does not
  prescribe the runtime's transition or blending policy.
- Across two synthetic translation wraps, accumulation has zero actor and
  child residual. Reset has maximum child displacement error `4` and RMS
  `sqrt(5.5) = 2.34520787991` source units. Synthetic quarter-turn wraps
  also preserve both boundaries under the chosen accumulation model.
- Noncommuting translation and rotation after a wrap distinguish the two
  accumulation orders by `sqrt(2)` source units despite matching rotation.

## Available runtime evidence

**Observed, later trace-v3:** the 30/40/60 resource runs resolved the same
decompressed archive content, generation 4, slot 3, member index 5 and
animation hash `5013c53b8444eb666a9dd239acd00fd5e844f9d3eb6f38036d43e35277b308a5`.
This improves the earlier basename-only resource candidate but does not bind
an actor or a unique runtime mount-path occurrence. All three stopped
`identity_changed` and had bounded event/sample losses. Their historical
route-v4 records lack capture-time provenance and are accepted by both readers
only as unverified. Current v4 provenance is validated by both readers; the
recomp compares binary hashes while the add-on reports recorded-only provenance
without host paths. Probe losses and actor-generation mismatches gate
correlation in both.
See [runtime animation evidence](RUNTIME-ANIMATION.md) for exact identities,
counts, hashes, and the remaining live-capture/ABI gate.

The later root summary has SHA-256
`1925e6b8a57dca8d06b0a91b8daa1787c5a59303832317d6093826cd5d0c38e3`,
zero matched transform samples, status `unavailable`, and `null` residuals
for retain, remove, consume, accumulate, alternate-order accumulate, reset,
and double application. These are unmeasured, not zero-error results.

**Historical v2:** the earlier instrumentation had fixed arrays of at most 256 controller and
64 each of queue/evaluation samples; full-buffer counters must accompany any
interpretation. Its pose hook only validates and counts mapped 64-byte
spans, without reading matrix contents. No actor, parentless bone or child
transform can be recovered from a pose-output count. A timestamp decrease is
only a candidate in the captured order, not proof of a loop boundary.

One previously validated resource capture has trace SHA-256
`7a0a80d6575bcf83f581f4d0c8c0b9e1093d93013607118307e62232adf92edd`.
Its validated private aggregate has SHA-256
`9812d435178f029eb9179f2ff0e12314a8c20ee46a92b646e9ee95e2e5e46302`.
The selected resource had 75 bones and two clips; no actor or controller was
bound. Its first 64 queue and 64 evaluation samples all use clip index 0,
with respective time ranges `0..60` and `1..64`; neither sequence contains
an adjacent same-clip decrease. It counted 2,181 queue calls, 4,354 evaluator
calls, 163,275 pose-output spans, 2,117 full queue-buffer drops and 2,113
full evaluation-buffer drops, with zero observed transitions and zero
invalid outputs. The saved prefix is not a representation of all later
calls and does not establish zero later wraps.

The private manifest found 21 members, all with animation SHA-256
`5013c53b8444eb666a9dd239acd00fd5e844f9d3eb6f38036d43e35277b308a5`,
matching only a basename fingerprint. This hash is present in the source
snapshot; its 75-bone/two-clip structural match is **candidate** evidence,
not proof of the resolver's winning package, an actor association, or an
indexed clip binding. Even a proven source hash alone would not provide
world/root/child transforms.

Another available resource-scoped trace, SHA-256
`b4b6780be4dcca4b2c46be0f671191c3a6ae181c92134a815cc846299deff5c9`,
has the same basename fingerprint and dimensions, not a proven common
winning member or actor. Its trace and route pass the corresponding
validator functions, but its original-speed target `0` is not an allowed
rate for the full manifest command; treat it as provisional. It retains
64 queue and 64 evaluation samples, again all index 0 and respectively
`0..60` and `1..64`, with no adjacent same-clip decrease or reported
transition. It recorded 2,177 queue calls, 4,346 evaluator calls, 162,975
pose spans and 2,113/2,109 queue/evaluation buffer-full drops. It does not
add actor binding or transform data.

A separate selected-resource trace,
`d96c3961d32b20380dbcca2c27fa018586b9e4679ef6c2b5faa2be1ae72ed030`,
has the same fingerprint and dimensions, but its route required a forced
stop and fails route validation; it is not accepted as a corroborating
run. An earlier invalid-mapping capture and unselected captures likewise
cannot establish motion behavior.

Two additional attempts used the existing actor-scoped probe, the isolated
dummy-audio diagnostic executable and a 30 FPS target. Both overlapped a
separate running game process; the retry was deliberately closed early rather
than interfering with it. These are **failed capture attempts**, not
validated gameplay observations:

- The 80-second attempt's trace SHA-256 is
  `f15a2647db616495e47999e5ee6802d6e848484e89d6452564a653855c82e26f`.
  It observed 982 queue calls and 1,956 evaluator calls but no selected
  actor, setup or controller calls, recorded samples, pose spans, or
  transitions. Thirteen Enter/Space input pairs were posted while the
  diagnostic window was foreground; consumption is unknown. A close was
  requested, but the process required a forced stop at 80.148 seconds. The
  recomp trace validator rejects the unselected capture and the route
  validator rejects the forced stop.
- The 65-second-limit retry's trace SHA-256 is
  `e7112b00518bd0fa7bbad0a6d1cb5ba0d768f16d0120409e207646d4c0f7dac3`.
  After four unsuccessful foreground requests and zero posted inputs, it
  was externally asked to close to avoid the other capture and exited
  normally at 28.046 seconds. It had no selected actor, recorded samples,
  queue/evaluator calls or pose spans. The trace validator rejects the
  unselected capture; the route validator rejects the lack of a
  script-recorded close request.

The existing input route attempts only Enter/Space, not controlled starts,
stops, directional turns or verified clip changes. Neither new attempt
captures a loop boundary. The original validated resource capture and
these attempts cannot supply a numeric runtime residual for **any** model:
all actor/root/child residuals are unavailable, not zero. Silent dummy audio
and overlapping processes also do not establish normal gameplay timing.

For a private v2 trace, run the summary without copying the trace:

```powershell
python -B tools\root_motion_report.py --trace '<authorized-trace>'
```

It reports a capture hash, sanitized dimensions, counters and bounded
sample coverage; all hypothesis residuals are `null` because the v2 schema
cannot contain the required transforms. Its checks are a bounded structural
summary, not a replacement for the recomp project's full trace/route
validator.

## Exact open gate

Capture a proven runtime binding from actor identity to winning package and
member SHA-256, source clip index, source root and child indices, and their
hierarchy. Record synchronized, finite actor-world, source root local,
evaluated root local and global, child local and global, intervening parent
and coordinate/basis transforms at a documented hook phase. Independently
measure the actor base/external movement before any root-motion transfer;
otherwise factorization into actor and root remains underdetermined. Record
monotonic timestamps, sample sequence/drop counts, input and actor state
events, clip index/time and blend weights, speed/turn controls, actual loop
flag and wrap counter, and exact endpoint/duplicate-key rules.

For at least two independently identified characters/profiles, collect
starts, stops, turns, clip changes, and at least two **observed** loop
boundaries per applicable repeated clip, with source and runtime sampling
synchronized. Apply the separate actor/root/child residuals above to each
candidate, including both accumulation orders and a double-application
check; report maximum and RMS values in a justified common basis. Reject
unproven matches, capacity-truncated intervals, missing baseline transforms
and ambiguous transitions rather than substituting source endpoint
statistics. The historical v2 hooks and later v3 capture lack the synchronized fields,
and their fixed buffers can fill before a boundary; further runtime
instrumentation and acceptance work are required. No optional Blender
extraction or reconstructed runtime motion is enabled by this investigation.

## Validation performed

Two independent complete inventory invocations emitted byte-identical
458,759-byte reports with the snapshot hash above; a third invocation with
`--check` returned `match`. The comparison JSON itself has SHA-256
`cd702e8b3325f8237632b57b1daadbce9537ea2c278acbb803febc428a14409e`.
An independent snapshot audit checked all profile/occurrence-weighted
count sums, cluster totals, 64-hex profile fingerprints and published string
values. The selected resource capture and route passed the recomp validator
functions, and this tool's trace command returned zero matched transform
samples and `null` hypothesis residuals.

On 3 November 2026, a fresh read-only recheck reproduced both byte-identical
inventory reports and the 90-byte `match` comparison, with the hashes above.
All discovery and classification error counters remained zero, and all 15
focused synthetic tests passed. This closes only the strict-profile source
inventory, not the runtime or Blender acceptance gates.

The following source-checkout commands passed with ordinary Python; tests
use synthetic fixtures, and the Blender-named operator-contract tests mock
`bpy` rather than launching Blender:

```powershell
$env:TMP = (Get-Location).Path
$env:TEMP = $env:TMP
$env:TMPDIR = $env:TMP
python -B -m unittest -q tests.test_root_motion_report
python -B -m unittest discover -s tests -q
python -m ruff check --isolated --select E4,E7,E9,F --no-cache tools\root_motion_report.py tests\test_root_motion_report.py
python -B tools\check_manifest.py
python -B tools\check_consistency.py
python -B tools\check_consistency.py --recomp-root '<recomp-root>'
```

The focused and full runs completed 15 and 310 tests respectively. Manifest
validation reported 38 archive files including the implicit manifest; both
local consistency and cross-repository receipt-schema parity passed.
Nothing here is a Blender, visual, writer, or in-game acceptance gate.
