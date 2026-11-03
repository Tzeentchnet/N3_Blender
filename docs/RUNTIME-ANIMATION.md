# Runtime animation evaluator research

## Decision and evidence boundary

**Status: bounded research; evaluator semantics remain unproven.** No mode-2
evaluator rule was sufficiently discriminated to
add an add-on evaluator or change its preview. In particular,
`source_fps_unverified` remains unchanged. The existing synthetic
`tools\deformation_matrix.py` preview oracle and its tests are a separate set
of hypotheses, not a runtime-conformance result.

This document uses **Observed** for a bounded capture or directly inspected
implementation, **Candidate** for an unverified relationship or prediction,
**Rejected** for a contradicted claim about this evidence, and **Unknown** for
semantics the available evidence cannot distinguish. A candidate matching the
available samples is not a proven general rule. Rejected captures are not
negative evidence about the game.

The analysis is source-only. Retail packages are read in memory, and private
captures remain in the recomp's ignored trace directory. No member names,
asset bytes, pose values, or host paths are stored in this document or the
analyzer's report. The later quaternion probe does sample bounded helper
inputs and outputs in private memory; only aggregate residuals are published.

## Later trace-v3 and route-v4 observations

**Observed, resource identity:** the 30/40/60 runs selected the same 75-bone,
two-clip BA. The resolver observed decompressed archive content SHA-256
`005d18eb412b3f74eeab5f57b23b76ecb0d98e8d04f78b1e0b164506e73ef240`
(9,439,232 bytes), archive generation 4, slot 3, member index 5, and member
SHA-256 `5013c53b8444eb666a9dd239acd00fd5e844f9d3eb6f38036d43e35277b308a5`
(94,850 bytes). One scanned compressed archive candidate has SHA-256
`385d3a1acfc2a0a7429e68a0e61daacf9380967a8063f93b7cb0b48e44fc9655`.
Content matching does not prove a unique runtime mount-path occurrence, actor,
AS/INFO binding, or gameplay role. Instance generation 10 and BA generation 9
are capture-local lifetime tokens, not reusable addresses.

The three dummy-audio resource routes requested 30, 40 and 60, posted
17, 7 and 15 input pairs respectively, exited normally, and all stopped
`identity_changed` before shutdown. Each retained 64 queue, 64 evaluator
and 128 quaternion samples; no controller sample or actor was bound.
The columns distinguish calls seen from bounded buffer losses:

| Target | Queue / evaluator calls | Queue / evaluator full | Events started / abandoned | Quaternion seen / parent dropped / per-evaluation full / total full | Invalid |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 30 | 1,036,447 / 43,221 | 213 / 209 | 678 / 422 | 8,690 / 1,672 / 6,506 / 384 | 11 |
| 40 | 1,269,998 / 79,450 | 236 / 232 | 724 / 468 | 9,447 / 1,856 / 7,079 / 384 | 11 |
| 60 | 2,485,860 / 179,545 | 446 / 442 | 1,144 / 888 | 16,380 / 3,536 / 12,332 / 384 | 11 |

Events in flight at flush, invalid quaternion input/output/context, lock
drops, concurrent and reentrant counts were zero; this does not undo the
other losses. The trace and route SHA-256 values, respectively, were:

| Target | Trace SHA-256 | Route SHA-256 |
| ---: | --- | --- |
| 30 | `fa2c3461f1e755fb02062ea7875785a92be4f5444a44eb0e441c48016eaf2cfa` | `6aabe1e05143aa12c9663f1e1195f9da1cfebae99699469b9f1eb22ec91df386` |
| 40 | `819e0385d651bb9c5359ec2ff63e77fbc311c467837efa8064d4532eccb2da5b` | `76f17261af113c9a8fd7053dd0fa1d3b4a38442598c56199766491faaa55e3de` |
| 60 | `a962dd6467ba06ae0a484f579e39dec56c62b19e9903ae09de6753c7e6eb8594` | `5343ae47c18ca13c7710fa512706793d60aeb8f9631dc52e5572791c6ed90439` |

The Original actor-scope trace SHA-256
`d18c538723b38986f79e400e2630258696e11a968d91d0b6298b227e21d926ce`
recorded 588 setup calls, all rejected for unsupported vtables; 587 shared a
known getter but were not accepted as actors. Its route posted 13 pairs and
exited normally; no selected actor, queue/evaluator samples or pose values
follow. Posted keys do not prove consumption.

**Preview-only, not conformance:** all 128 retained helper samples at
`0x8229a214` had the same aggregate results in each run. Against candidate
raw component lerp, 118/128 component comparisons matched within the analyzer
tolerance, maximum component residual `3.2209939269001175e-5` and RMS of
maximum-component residuals `6.867796401602378e-6`. Normalized lerp matched
71/128, maximum `3.081118715775322e-5`, RMS
`1.1722786889888299e-5`; unit-input slerp matched 71/128, maximum
`3.081118715775322e-5`, RMS `1.1721430130508177e-5`. The tested samples did
not discriminate raw versus normalized, normalized versus slerp, or
preserve-sign versus shortest-path predictions at the stated tolerance.
They do not supply a fractional evaluator-frame input, negative-dot case,
unequal duplicate-key case, simulation clock, or full local pose. Host-clock
comparisons are not source-FPS measurements. No algorithm is established.

The sanitized five-run runtime report SHA-256 is
`d04a79f7850433cac8abef947a090f6be488117efef695087af675a7092cad80`;
the root report is
`1925e6b8a57dca8d06b0a91b8daa1787c5a59303832317d6093826cd5d0c38e3`.
The retained historical v4 routes lack `binary_provenance`; both readers
accept them as `unverified_historical_v4_route`. Historical v3 routes without
the field are `unverified_legacy_route`. Current v4 provenance fields are
accepted and validated by both readers: the recomp compares recorded hashes
with inspected binaries, while the add-on reports
`recorded_not_independently_verified` without host paths. A hash match does
not prove which binaries were loaded. Both readers exclude correlations with
signal/quaternion probe losses or mismatched actor generations. Do not alter
old routes or treat caller-supplied hashes as capture-time attestation; the
recorded observations remain limited evidence, not runtime acceptance.

## Historical v2 probe capabilities and blind spots

The earlier retained-call v2 probe had these addresses and independently bounded
arrays:

| Hook / guest return | Recorded information | Capacity |
| --- | --- | ---: |
| `0x82093be8` setup | Actor, manager, instance, BA, signal and INFO identities, when actor scope binds successfully | One selected identity |
| `0x82080158` controller | Before/after clip and time, step, caller | 256 |
| `0x82252bd8` queue | Clip, floating-point frame argument, caller | 64 |
| `0x82298ff0` evaluator | Queue count, clip, time, caller, pose-call count | 64 |
| `0x82249628`, return `0x8229ad64` | Count of mapped 64-byte matrix output spans during the selected evaluator | Count only |

**Observed:** this probe does **not** read or serialize matrix components,
local translation, scale, quaternion values, source keys, or a pose checksum.
An output count is not an output value, a finiteness check, or a conformance
comparison. It also has no per-event monotonic/simulation timestamps or shared
cross-stream sequence IDs. The independently truncated controller, queue,
and evaluator arrays must not be zipped by position. Binding in resource scope
specifically leaves actor, signal and INFO identities unbound. The probe stops
on several safety failures or two observed actor clip transitions; it does not
record a loop counter.

The name fingerprint is FNV-1a of a case-folded basename, not a cryptographic
archive/member identity. Matching member hash, bone count and clip count
provide a **Candidate**, not proof of the resolver's winning package. Guest
heap addresses are useful within a capture only and can be reused.

## Historical v2 captures and identities

All runs below used isolated user/cache roots, a 120-second limit unless
otherwise noted, and the same locally rebuilt silent dummy-audio diagnostic
executable. The active host SHA-256 was
`0ac0580eafeb68cc4ae355231cac8e8c8b479529a86c941373cd2cab64027807`,
the diagnostic runtime DLL was
`c28d2afb3364d633e211e3598121ac12b410649b6e3882153facd334179260a0`,
and the pinned game executable was
`0fe8973b6ff45d3f8bd03a51a8c0d8cdf278b3d43e793497777e075f4e94a804`.
Dummy audio is not evidence of audible playback, normal timing, or equivalence
to the supported SDK runtime. Posting keys is not proof the game consumed
them.

| Run ID | Requested clock / scope / clip | Retained controller / queue / evaluator | Route and observation |
| --- | --- | ---: | --- |
| `trace-resource-30-d` | 30 / resource / all | 0 / 64 / 64 | **Observed:** normal exit, selected resource |
| `addon-research-original-all` | Original (`0`) / resource / all | 0 / 64 / 64 | **Observed:** normal exit, selected resource |
| `addon-research-40-clip0` | 40 / resource / 0 | 0 / 64 / 64 | **Rejected:** 90-second route required a hard kill despite writing a capture |
| `addon-research-40-retry` | 40 / resource / all | 0 / 0 / 0 | **Unknown:** normal exit but no foreground input or selected resource |
| `addon-research-40-clip0-retry` | 40 / resource / 0 | 0 / 64 / 64 | **Observed:** normal exit, selected resource |
| `addon-research-60-all` | 60 / resource / all | 0 / 0 / 0 | **Unknown:** normal exit but no foreground input or selected resource |
| `addon-research-60-retry` | 60 / resource / all | 0 / 64 / 64 | **Observed:** normal exit, selected resource |
| `addon-research-30-clip1` | 30 / resource / 1 | 0 / 0 / 0 | **Observed:** normal exit, selected resource, no retained matching-clip sample |
| `addon-research-30-actor` | 30 / first actor / all | 0 / 0 / 0 | **Rejected:** hard kill; no actor setup or selected identity |

The first 40 attempt's ungraceful exit makes it ineligible for conformance,
regardless of its retained values. In the 40 retry and 60 attempt, a window
and input-idle state were observed but foreground activation failed on 21
attempts per run, so no keys were posted. The clip-1 run posted 21 input
pairs, selected the resource, and counted 4,360 combined clip-filter misses;
it retained no clip-1 queue/evaluator sample. This is not a claim that clip 1
never runs elsewhere. The excluded actor attempt recorded 2,177 queue and
4,346 evaluator calls but no setup call or actor binding; it cannot establish
which actor, if any, owned those calls.

The usable Original, 30, 40 and 60 captures each retained 64 queue and 64
evaluator samples, all clip `0` and all integer-valued. Per capture, the queue returns
were `0x82179fbc` once and `0x8217ad4c` 63 times; all evaluator returns were
`0x8229ea98`. Each retained evaluator array counts 4,800 mapped pose-output
calls. Queue/evaluator capacity drops were respectively 2,113/2,109 for
Original, 2,117/2,113 for 30, 2,893/2,889 for 40, and 4,748/4,744 for 60.
Invalid, invalid-output, lock-drop,
reentrancy, concurrency, and in-flight-at-flush counts were zero. These
arrays are early bounded samples, not a complete timeline.

The capture SHA-256 values for the 30, Original, rejected 40, accepted 40,
60 retry, and clip-1 runs are respectively:

```text
7a0a80d6575bcf83f581f4d0c8c0b9e1093d93013607118307e62232adf92edd
b4b6780be4dcca4b2c46be0f671191c3a6ae181c92134a815cc846299deff5c9
d96c3961d32b20380dbcca2c27fa018586b9e4679ef6c2b5faa2be1ae72ed030
8cdcb86263cd2a735e5975e63f7f97e61d9c6b7a6c79fbd62d8f43620bbc03dd
1b6e12e3ef9e7ef26dc5ee6f68b858cd14ef88f277eb3634ce6df1212ed1fb41
b5c6211605c087f7f643463fc4eacf87f0b5e6b33cb50c6ff0ba3c7bfa5c69a2
```

**Observed:** the selected resource had 75 bones, two clips, basename
fingerprint `0x9ded20c7cf964a29` of length 16, manager `0x82b48938`,
instance handle 13 and BA handle 1. Its actor and resolved archive are
unknown. The independently validated 30 aggregate reports 21 matching
members in 36 candidate character archives, all with member SHA-256
`5013c53b8444eb666a9dd239acd00fd5e844f9d3eb6f38036d43e35277b308a5`.
The matching strict-parser candidate has frame counts 91 and 161. In clip 0
it has 12 translation, 431 rotation, and zero scale keys; there are no
adjacent repeated keys. The retained inputs include zero but not candidate
count-minus-one or count. These source facts do not prove package resolution,
frame-count semantics, or a first/last output rule.

The recomp manifest validator accepted the 30, 40 and 60 captures and found
the same 21 candidate members for each. Their aggregate SHA-256 values are
respectively
`9812d435178f029eb9179f2ff0e12314a8c20ee46a92b646e9ee95e2e5e46302`,
`470895386ea6aa9e43dfcd4d9a9c14c04ee17940c7223f0586e97bae02a75f00`, and
`f2c56de0f2d55c46c0b29ed04d4183aa551a1eda4c579b182d75946a8f3fa9d9`.
For closeout, the recomp's trace and route validators, candidate scan and
local build/audio provenance reproduced the 30 aggregate exactly in memory:
36 candidate archives, 21 matching members, and the same aggregate hash.
That capture's recorded base was recomp
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`, not the later closeout HEAD;
neither the historical build hash nor the candidate match establishes actor
identity or resolver selection.

As **separate, source-only contexts**, the existing aggregate deformation
matrix identifies at least these distinct animation payload profiles:

| Source animation SHA-256 | Bones / clips | Repeated rotation-key pairs | Runtime actor/clip binding |
| --- | ---: | ---: | --- |
| `f0ef7231912e399bf226e13502b1de7e0b99957feecff895eb732eb3fe396d58` | 75 / 162 | 188 | Unknown |
| `d3904f0be068099c2b9610387d0b71f5cc7a3ecb58fe780d1ae3b83d1de9bdea` | 91 / 43 | 135 | Unknown |

Those are different profile hashes, not two proven gameplay characters and
not runtime comparisons. Across the 36 character archives, a separate
in-memory scan found 67 distinct BA payload hashes: 49 passed the existing
strict character parser and 18 did not. The 49 accepted profiles contained
294,662 translation and 2,959,561 rotation keys, including 3,508 adjacent
equal-time rotation pairs; none differed by more than `1e-6` in any stored
component. No adjacent equal-time translation pair and no scale key appeared
in those accepted profiles. Parser rejections and unscanned resources prevent
treating these source observations as universal.

The inspected equal-time pairs cannot discriminate first/last ordering at the
analyzer's default tolerance. A second runtime-identified character/profile
is still required.

## Hypotheses: proved, rejected, and unknown

**Proved runtime evaluator rules:** none. **Rejected evaluator algorithms:**
none; the later helper residuals above are insufficient to establish one.
The following
claims about the evidence are **Rejected**: a pose-call count is a measured
pose; the v2 arrays provide aligned input/output pairs; a basename match
identifies the winning member; or a requested host clock alone proves source
FPS. No particular FPS, interpolation, or boundary algorithm is rejected
merely because it was not observed.

| Question and competing explanations | Outcome and discriminating evidence still needed |
| --- | --- |
| Source FPS: 24/25/30/40/60, or another rate | **Unknown.** All four modes yield integer source-like inputs but no timestamped, speed-qualified, unwrapped controller interval. A launch target is not an observed source rate. |
| `frame_count`: sample count, exclusive end, inclusive end | **Unknown.** Candidate clip 0 has count 91; the retained arrays never reach 90 or 91. Sample-count and exclusive-end models can be observationally equivalent without a separately defined completion/period contract. |
| Translation: linear, left/right hold, another curve | **Unknown.** Candidate clip 0 has three varying adjacent translation intervals, but no matching local translation output. Integer-only source input also cannot distinguish subframe behavior. |
| Quaternion: component lerp, normalized lerp, unit-input slerp, shortest/long path, sign canonicalization | **Unknown.** Source-key norms and negative dots do not establish evaluated quaternion behavior. A matrix alone cannot identify quaternion sign. |
| Repeated-key order: first, last, or another search/order rule | **Unknown.** The selected candidate's two clips have no repeated-key pairs; repeated keys in the two separate source profiles above were not runtime linked. |
| Scale: default, hold, linear, other behavior | **Unknown.** The selected candidate has no keyed scale, and the probe does not record an output scale. |
| First/last sample, loop wrap, transition and completion | **Unknown.** No linked controller/flags, boundary-triggered output, or complete stream was captured. A long wall-clock route with full buffers is not a loop-boundary observation. |
| Static, looping, locomotion, high-motion gameplay roles | **Unknown.** The resource has no actor/gameplay binding; motion-based preview labels are not runtime semantics. |

For candidate clip 0, the maximum deviation of stored quaternion key norm
from one is approximately `4.57e-8`; clip 1 is approximately `4.52e-8`.
Those are source structural residuals, not output-normalization measurements.
Clip 1 has three adjacent quaternion intervals with a negative dot product,
which could distinguish shortest-path hypotheses if this exact member and
clip were bound and sampled at subframes. The clip-1 filtered route did not
do that.

**Observed, static call-site limitation:** at the dominant queue return
`0x8217ad4c`, `sub_8217ad08` loads a float from its object at `+208` and a
row from `+216` before calling `0x82252bd8`. This site does not itself
establish how the float was produced. Other documented actor paths use
`fctiwz` before their queue call; those paths are not interchangeable with
this captured caller. Integer inputs here do not prove universal truncation.

The `Original` option requests `0`, restoring a recognized clock's native
setting in the frame-rate hook. The 30/40/60 options affect both presentation
pacing and recognized game-clock initialization. Neither their requested
presentation targets nor clock step alone establish the number of source
animation frames advanced per simulation second.

### Reproducing the bounded routes

The current recomp runner accepts `Original`, `0`, `30`, `40`, and `60`; each
run ID must be new. From the recomp root, set `$traceExe` to the ignored
diagnostic executable and, for example, run:

```powershell
pwsh -NoProfile -File tools\animation_trace_run.ps1 -RunId unique-40 `
  -Seconds 120 -FrameRate 40 -Scope resource -Clip all -ActivateWindow `
  -AudioBackend dummy -Executable $traceExe
```

For an Original-target route, the current runner accepts the target directly:

```powershell
pwsh -NoProfile -File tools\animation_trace_run.ps1 -RunId unique-original `
  -Seconds 120 -FrameRate Original -Scope resource -Clip all -ActivateWindow `
  -AudioBackend dummy -Executable $traceExe
```

Both use the runner's bounded close/kill and finally cleanup. Inspect the
route before using a capture. The historical Original capture used an earlier
in-memory runner variant; it does not gain provenance retroactively. The
readers now agree on the route contract, but fresh actor-bound capture and
ABI/identity evidence are still required for end-to-end runtime validation.

## Source-only analyzer

`tools\runtime_animation_analysis.py` accepts one or more v2/v3 capture and
v3/v4 route pairs, including validated v4 `binary_provenance` when present.
Each trace must be named for its schema version in a `user` child of the route
directory, alongside `route.json`. This sibling check is not a cryptographic
route/capture binding. The tool bounds and validates fields,
hook addresses, counters, samples, finite numbers, route state, actor/resource
claims, and clip filters. It reports empty, forced, failed, unsafe, or
stopped captures as ineligible rather than converting them into evidence.
Saturation is reported separately; absence of a full-buffer count does not
prove complete coverage.

From the add-on source checkout, use explicit local input variables:

```powershell
python -B tools\runtime_animation_analysis.py --run $trace $route
python -B tools\runtime_animation_analysis.py --run $trace $route --archive $candidatePak
```

Repeat `--run` for additional pairs and `--archive` for candidate packages.
Package members are parsed only in memory. The output contains aggregate
counts, fingerprints, hashes, numeric input coverage, return addresses and
residual ranges, not source key/pose values, names or input paths. A basename
match remains candidate-only; a resolver-observed content identity has the
narrower meaning described above. A malformed input gives a generic error,
not the input path.

For the closeout recheck, the analyzer ran twice on the 30, Original,
accepted 40 and accepted 60 captures, plus the empty clip-1 and forced-stop
40 attempts, with one of the 21 matching candidate archives. The four usable
routes were eligible; clip 1 had no retained matching samples and the forced
40 route was ineligible. All six had zero recorded pose values. The outputs
were identical at 35,790 bytes, SHA-256
`5b1fbe62898937f29a1c355cc6ed0d865b566dc1f8c5c89cd6bdf786d81ba62e`.
The archive was selected deterministically from the matching candidates; it
does not identify the runtime resolver's winner.

The optional `--cases $caseFile` input is a **research case set**, not a
recomp trace or an export schema. It uses
`n3.animation-hypothesis-cases`, version `1`, with provenance `synthetic` or
`unverified_observation` and a bounded `cases` list. See the synthetic
fixtures in `tests\test_runtime_animation_analysis.py` for exact field shapes.
The analyzer never verifies that this input originated in the game and never
promotes it to runtime proof:

- `vector` compares linear and endpoint-aware left/right hold for translation
  or scale.
- `quaternion` compares raw and normalized component lerp and unit-input
  slerp, each with preserve/shortest path and preserved/`w >= 0` output
  sign. An antipodal long-path slerp or zero normalization is unavailable,
  not silently assigned a fallback. Orientation-only comparisons normalize
  and treat `q` and `-q` as equivalent; they cannot prove sign.
- `repeated_key` compares first and last file-order values only at the
  repeated frame; equal predictions remain ambiguous.
- `fps` compares candidate source rates only over an explicitly supplied,
  continuous, unwrapped simulation-time interval and known speed multiplier.
  It does not substitute the presentation target.
- `frame_count`, `loop`, `transition`, and `completion` compare
  **externally supplied event predictions**. The tool does not invent
  completion rules from a frame count.

Numeric comparisons use absolute tolerance `1e-5` plus relative tolerance
`1e-6` per component. Residuals are maximum component differences, not
validated world-space distances. A unique match is only unique among the
defined candidates, and only if every other candidate actually mismatches;
an unavailable calculation is not a rejection. Equal or indistinguishable
predictions remain ambiguous.

## Required next capture and conformance gate

First diagnose post-setup actor, instance, and BA identity and the
`identity_changed` stops without weakening identity checks. Reader parity
does not validate the live capture ABI, actor binding or runtime behavior.
Any further recomp-side instrumentation change requires separate review.
The following concrete fields and route are needed:

1. At the actual resolver/load boundary, capture a stable load-generation
   token and hashes of the **winning** archive and BA member, plus validated
   actor/vtable, manager/instance/BA handles, signal/INFO linkage, track mode,
   source clip index and source frame count. A name match or recycled heap
   address is insufficient. Retain original calls and safety bounds.
2. Record a monotonic event/tick ID and measured simulation-clock delta with
   each controller before/after state, speed multiplier, clip, loop/transition
   flags, blend state, completion state, and queue/evaluator correlation ID.
   Record drops and trigger-relative loss. Include previous-clip/blend queue
   path `0x82252c38` when its ABI and ownership are validated.
3. Capture the selected bone and direct **local** translation, scale and
   signed quaternion before composition at the same evaluated time, or a
   validated local matrix with explicit parent/basis information. Identify
   source key order and neighboring frame indices from the exact member in
   memory. The output at `0x82249628` is a matrix-copy candidate; capturing
   that matrix alone cannot resolve quaternion sign or prove local-space
   semantics. The `0x8229b348`/`0x8229b7d0` sampling paths and VMX helper
   `0x8229ca98` are candidates requiring ABI/call-path verification, not
   established universal evaluator hooks.
4. Use bounded trigger/ring capture rather than only the first 64 entries.
   For at least two actually identified characters/profiles, acquire
   independently identified static, looping, locomotion and high-motion
   clips; sample integer and fractional times, exact and differing repeated
   keys, both positive and negative quaternion dots, `0`, count-minus-one,
   count, and either side of loop/transition/completion boundaries. Include a
   genuinely keyed-scale profile, or exercise synthetic scale keys in an
   isolated in-memory evaluator harness without enabling a native writer.
5. Repeat equivalent bound observations under Original, 30, 40 and 60 using
   the measured simulation clock, not the requested presentation target.
   Compare every channel to explicit competing candidates and record
   sanitized per-candidate residual ranges. Preserve unknown where no sample
   discriminates candidates, where capture provenance is incomplete, or
   where pose-space/sign ambiguity remains.

Only a runtime-proven rule, with an explicit scope and regression cases,
belongs in a pure add-on package module. Full evaluator acceptance still
requires representative static/looping/locomotion/high-motion clips across
multiple characters and integer/subframe times. This research does not pass
those gates, change the mod stager, enable any writer, or claim in-game
deformation validation.
