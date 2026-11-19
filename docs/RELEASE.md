# Local-only release and archive contract

This is a future release procedure, **not evidence that its gates have passed**.
The source version `0.14.1` is an ungated candidate; `0.14.0` is an earlier
completed release and must not be replaced. The character baseline below has
been checked, but complete private-corpus release coverage and acceptance
criteria for every applicable format remain open. A `0.14.1` Blender 5.2.2
synthetic source/save-reopen smoke passed and a private deformation preview
ran on the validated integration changes; they are not the clean-pinned
release gate. A Blender-built `0.14.1` release ZIP and isolated-installed
release have not been claimed and remain required.

Release ZIPs and release hashes stay local. `dist/` is ignored: never commit
it, upload ZIPs, attach them to a GitHub release, or distribute them
elsewhere. Do not copy extracted game data into this repository or any archive.
Saved `.blend` files can contain retail-derived textures and must also stay
private. Only synthetic redistributable fixtures belong in tests; the reviewed
snapshot contains aggregate counts and hashes, not retail payloads.

## What goes in the ZIP

The manifest has a literal list of individual shipped files: the add-on
entry point, its Python modules, `LICENSE`, `README.md`, and seven shipped
documents under `docs/`: 45 explicit paths. Blender 5.2 adds
`blender_manifest.toml` **implicitly**, for 46 archive members; do not add it
to `[build].paths`. The shipped documents include the detailed
[runtime animation](RUNTIME-ANIMATION.md), [root motion](ROOT-MOTION.md), and
[attachment evidence](ATTACHMENT-EVIDENCE.md) records. Tests, tooling,
source-checkout snapshots, private traces and other private data, caches,
`dist/`, and other unlisted paths are not shipped. Shipped documents must not
contain host-specific paths. If the shipped files intentionally change, review
both the manifest list and the independent allowlist in
`tools/check_manifest.py`.

The standard-library manifest check verifies the project's contract, not every
rule of Blender's extension validator. The archive check verifies the exact
file set, safe and unambiguous names, regular files, no encrypted entries,
successful CRC reads, and byte equality with the current source, including the
implicit manifest. This project's ZIP profile also rejects member or archive
comments, extra fields, ZIP64 members, and unlisted data before, between, or
after members; the ordinary Blender and CI builders do not need them. A
deterministic `-ci-candidate.zip` exercises those checks without Blender. It is
**not** a Blender-built ZIP and never proves a Blender, corpus, install, or
release gate.

## Portable packaging CI

`.github/workflows/checks.yml` is configured for pushes on all branches,
pull requests, and manual dispatch on Ubuntu 24.04 and Windows 2022 with
Python 3.13. Its JSON syntax is also YAML, so the standard-library tests can
verify the workflow structure without an additional parser dependency. The
workflow uses read-only contents permission, pinned action commits, and does
not persist checkout credentials. The hosted
[push run 41683738344](https://github.com/Tzeentchnet/N3_Blender/actions/runs/41683738344)
on 3 November 2026 checked add-on commit
`fd27105854501f2edd701c71f01a9578b78a53bd`. Both Python 3.13 jobs,
`ubuntu-24.04` and `windows-2022`, concluded `success` and each ran 316 tests
with `OK`. The run-artifacts API returned `total_count: 0`; the workflow has
no upload or release step. That run checked 41 archive members; the subsequent
42-member contract included `n3_blender/signals.py`. The current 46-member
contract additionally includes the attachment preview modules,
`n3_blender/signal_capture.py`, and this development status guide. This
historical run covers that commit only, not subsequent changes.

Each fresh runner compiles Python, runs the complete synthetic unit suite,
checks the manifest and local repository consistency, builds a disposable CI
candidate under ignored `dist/`, and checks its exact members and source
bytes. The consistency check verifies both source links and local links from
shipped Markdown against the manifest's archive members, including the
implicit manifest. Compilation caches and `tempfile` scratch are directed
under `dist/`; the tests remove their project-local synthetic fixtures.
Candidate hashes and aggregate file counts may appear in CI logs, but the ZIP
is never uploaded or published. CI uses no retail fixtures or Blender and does
not check recomp parity or the receipt schema; those require the separate
pinned local checks. A successful CI run is not a private-corpus, Blender,
staging, in-game, or release acceptance gate.

## Recorded integration checks

**Observed, latest local lane:** system Python 3.12.10 and Blender's bundled
Python 3.13.13 each passed 456 synthetic tests without launching Blender.
The source manifest currently checks 45 explicit paths and the implicit
manifest, 46 archive files in total, with nine import registrations and zero
exports. This integration lane began from clean base revisions add-on
`fd27105854501f2edd701c71f01a9578b78a53bd` and recomp
`bc062b2b7b148ae5f53cf14bfc69464f1ada2d37`. Current changes were validated
on top and are not included in those hashes; neither hash is a release pin.
Both readers validate route-v4 provenance; the recomp compares binary hashes
while the add-on reports recorded-only provenance. Signal/quaternion loss and
actor-generation correlation gates agree. Live actor-bound capture and ABI
evidence remain open as described in
[runtime animation evidence](RUNTIME-ANIMATION.md).

The final integration validation immediately before this documentation-only
follow-up built and source-checked an in-memory CI candidate: 45 files,
248,538 bytes, SHA-256
`87690f9889c2e61753a4cadb7508a0932738466ba2e388fedcc6481fcdd596cc`.
It was not a Blender-built ZIP or release artifact. Since the README and
evidence documents are shipped, the later documentation edits change the
archive bytes; this hash identifies the verified pre-follow-up snapshot, not
the current source or a future release. Recompute the candidate hash whenever
shipped content changes.

**Observed, Blender preview only:** Blender 5.2.2 synthetic source,
Action-switch, detached-preview and save/reopen smoke passed. The private
deformation runner measured six hash-selected pairs and 54 samples, passing
the bone preview thresholds only; status remains `preview-regression-only`.
No vertex thresholds were applied, metre and release approval were false, and
its intentional exit code was `2`. Exact per-profile residuals and the
reproduction command are in
[the deformation matrix](ROADMAP.md#private-blender-preview-comparison).
These runs did not build or isolated-install a `0.14.1` release ZIP.

An earlier `0.14.1` closeout used system Python 3.12.10 and Blender's bundled Python
3.13.13 executable, without launching Blender. Compilation and all 316
synthetic unit tests passed under each interpreter; 158 focused corpus,
deformation, root, attachment and evaluator tests passed. The then-current
manifest and standalone/cross-repository consistency checks passed for 41
archive members.
The recomp's locked standard build passed all 50 native tests, including its
three trace instrumentation tests. Its full available Python discovery passed
112 tests; the focused mod/static-trace/trace-manifest/signal/contract suites
passed 67 tests, and its contract checker passed. Scoped correctness lint
passed in both repositories. These are local results, separate from the
hosted run, and not Blender, visual, staging, or in-game approval.

The historical read-only reports below were checked against the selected
owned corpus and then-existing captures. All repeated JSON outputs were
byte-identical; only hashes, counts and classifications are recorded here.
Their tools and snapshots are available in the source checkout, not the
extension ZIP. The root comparison was rechecked twice on the integration
changes with the same 90-byte hash and `match` status.

| Check | Result | Stdout bytes / SHA-256 |
| --- | --- | --- |
| Character snapshot `--check` twice | match | 103 / `3b0a36d794e247105482c80952a14a90626630af5b6d6ad23b338f1d2999c02b` |
| Deformation snapshot `--check` | match | 90 / `b06aa4f2e09ca3189f72ea93e3a4a93d16444823914f76f24136655935c18198` |
| Root snapshot `--check` | match | 90 / `cd702e8b3325f8237632b57b1daadbce9537ea2c278acbb803febc428a14409e` |
| Four-trace attachment report twice | 44 item candidates; no measured attachment residuals | 524,901 / `7b0900d6c611fc31bd9112bb4fdb7bbbf990a1198fd6c3cb6e4d5cf78f4fa057` |
| All-package signal report twice | 85 AS payloads; 86 candidate triples | 8,531 / `bc6d91dab16063a1a826ad001a318c2019377077750f4d5d1935bc97782590a7` |
| Six-run runtime analyzer twice, one candidate archive | four eligible, two ineligible; no pose values | 35,790 / `5b1fbe62898937f29a1c355cc6ed0d865b566dc1f8c5c89cd6bdf786d81ba62e` |
| Root trace summary | zero matched transforms; all seven residuals `null` | 2,881 / `159ddc5422994ce9b0b6d87a74f5e37c96ef52a3c5d90c2bef237af37d270f78` |

The deformation and root snapshot file hashes are respectively
`accbc98b166999672ea628dd0bb54c33acca51ab858ee380200240f37ec7e28f` and
`9335eeecb6416167979dbfcf21bc1ed441ee466a4b696496e491ebf5822a090b`.
At that earlier checkpoint the recomp's trace/route and provenance validator
also reproduced the
30-target aggregate exactly in memory, SHA-256
`9812d435178f029eb9179f2ff0e12314a8c20ee46a92b646e9ee95e2e5e46302`:
36 candidate archives and 21 matching members, with no actor binding.
The source-only commands and thresholds are documented in
[the deformation matrix](ROADMAP.md#a4-multi-character-deformation-validation),
[root evidence](ROOT-MOTION.md), [attachment evidence](ATTACHMENT-EVIDENCE.md)
and [runtime evidence](RUNTIME-ANIMATION.md); the signal command and source
fingerprints are in the recomp's `docs/NATIVE-CODE.md`. Those historical
basename candidates did not prove a resolver-selected member, live actor or
effect. Later trace-v3 observations matched one resolver-selected
archive-content/member identity, but not a live actor or effect; both readers
accept their older v4 route shape as unverified, without retroactive binary
provenance.

At the earlier foundation checkpoint on Windows, the complete synthetic suite
passed 218 tests under Python 3.12.10 and 218 under Blender's bundled Python
3.13.13 without launching Blender. Compilation, the then-current manifest
validation (37 members), standalone and
`--recomp-root` consistency, and the recomp's 29 mod/contract tests and
contract checker also passed. Those counts describe that earlier checkpoint,
before the additional evidence documents and tests. The placeholders below
must be replaced with local paths; do not commit their values. From the
companion source checkout:

```powershell
$BundledPython = '<bundled-python-executable>'
$Recomp = '<recomp-checkout>'
$Scratch = Join-Path (Get-Location) 'dist\foundation-check-scratch'
New-Item -ItemType Directory -Path $Scratch -Force | Out-Null
$env:TMP = $Scratch; $env:TEMP = $Scratch; $env:TMPDIR = $Scratch
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPYCACHEPREFIX = Join-Path (Get-Location) 'dist\foundation-check-pycache'
python -B -m compileall -q __init__.py n3_blender tools tests
python -B -m unittest discover -s tests -q
& $BundledPython -B -m unittest discover -s tests -q
python -B tools\check_manifest.py
python -B tools\check_consistency.py
python -B tools\check_consistency.py --recomp-root $Recomp
```

Ruff is not part of the CI workflow and no repository Ruff configuration
defines a clean broad-lint baseline. The locally installed Ruff 0.17.0
reported 100 diagnostics in an unconfigured broad scan, including three
pre-existing unused imports and style findings; that broad scan did **not**
pass. The following explicit correctness-rule check passed. The narrow `F401`
exception covers those three existing imports; the `E402` exceptions cover
scripts that intentionally adjust the module search path before importing:

```powershell
python -m ruff check --isolated --select E4,E7,E9,F --no-cache `
  --per-file-ignores 'n3_blender\blender_character.py:F401' `
  --per-file-ignores 'tests\blender_smoke.py:E402' `
  --per-file-ignores 'tools\inspect_asset.py:E402' `
  --per-file-ignores 'tools\character_corpus_report.py:E402' `
  __init__.py n3_blender tools tests
```

For the recomp checks, switch to its checkout and keep synthetic scratch in
that repository, not the owned extraction or its real `out\game`:

```powershell
Set-Location $Recomp
$Scratch = Join-Path (Get-Location) 'out\foundation-check-scratch'
New-Item -ItemType Directory -Path $Scratch -Force | Out-Null
$env:TMP = $Scratch; $env:TEMP = $Scratch; $env:TMPDIR = $Scratch
$env:PYTHONPYCACHEPREFIX = Join-Path (Get-Location) 'out\foundation-check-pycache'
python -B -m unittest tools.mods_test tools.check_blender_contract_test -q
python -B tools\check_blender_contract.py
python -m ruff check --isolated --select E4,E7,E9,F --no-cache tools\mods_test.py tools\check_blender_contract.py tools\check_blender_contract_test.py
```

## Recorded private character snapshot

The aggregate-only source-checkout snapshot
`docs\snapshots\character-animation-0.14.0.json` is an
`n3.character-corpus-snapshot` envelope, schema version `1`, with
`report.complete: true` and file SHA-256
`dfebfcd60b38d090b6cca0d36ffc8286712714d3be0ceacc308946563b28240a`.
On 3 November 2026 its current reader reproduced these counts from the owned
extraction: 36 character package pairs; 3,122 descriptors, of which 3,121
are candidates; 173 exact links, 150 numeric-suffix links, and 2,798 missing
links. The 323 linked candidates address 245 members, including 26 shared
members; 440 of 685 animation members are unreferenced. The candidate gate
accepts 105 and rejects 218 (115 model headers, 61 non-marker-2 models,
21 mesh records, and 21 weight streams without indices); the remaining 2,798
are not attempted.

The 685 animation member occurrences represent 67 unique payloads. Of those,
49 unique payloads are accepted, 11 contain trailing data, and seven fail the
inverse-bind profile; occurrence counts are 565, 57, and 63 respectively.
The accepted unique population contains 3,109 bones, 2,349 clips, 147,179
frame slots, 294,662 translation keys, 2,959,561 rotation keys, and zero scale
keys. Name/parent fields each number 3,109. Their post-NUL tails contain
749,373/754,486 bytes, including 194,837/187,800 nonzero bytes across
1,747/1,779 fields. Padding contents remain private. The hierarchy
composition tolerance is `1e-3`, with worst selected corpus error below `8e-6`.
The scan also inventories one weapon resource/texture pair; it proves no
attachment socket or transform.

The original local comparison was run from the add-on checkout at HEAD
`6d8f7b2d67de550da81e4dda23a7041817a1c450` against recomp HEAD
`62ebd5c139ff9bd169dd3b8eca7c9cd5bb5c0a16`. That comparison included
integration changes beyond those cited base commits, not clean release
provenance. The earlier closeout used recomp base
`74897d56dfc9ed853a752a4ffd853040d63526a4` with additional integration
changes. The later clean base revisions and validation on top are recorded
above. Run the
read-only check with the owned input:

```powershell
$OwnedCorpus = '<owned-packed-resource-root>'
python -B tools\character_corpus_report.py $OwnedCorpus --check docs\snapshots\character-animation-0.14.0.json
```

It returned exit `0`, `status: "match"`, and `changes: []` twice. To repeat
the two scans and compare the actual stdout bytes without writing report files:

```powershell
@'
import hashlib, subprocess, sys
command = [
    sys.executable, "-B", r"tools\character_corpus_report.py",
    sys.argv[1],
    "--check", r"docs\snapshots\character-animation-0.14.0.json",
]
first = subprocess.check_output(command)
second = subprocess.check_output(command)
if first != second:
    raise SystemExit("comparison JSON differs")
print("bytes:", len(first), "SHA-256:", hashlib.sha256(first).hexdigest())
'@ | python -B - $OwnedCorpus
```

Both outputs were identical: 103 bytes, SHA-256
`3b0a36d794e247105482c80952a14a90626630af5b6d6ad23b338f1d2999c02b`.
The snapshot's `complete` field means discovery and classification completed;
it does not approve every format, a writer, staging, Blender, visual, or
in-game behavior. Neither the snapshot nor this command is included in the ZIP.

## Immutability and prerequisites

- One completed release version identifies one immutable set of source bytes
  and one release ZIP SHA-256. Never overwrite an existing versioned release
  ZIP or reuse a completed version for different bytes, even if an old ZIP has
  been deleted. If anything shipped changes after release, increment the
  manifest version and repeat **all** gates for that new version.
- Before building, review the complete local release history, not just the
  files currently in `dist/`, to confirm the version has never been completed.
  The build wrapper refuses an existing versioned ZIP, but cannot know about a
  deleted or previously distributed one.
- Record the Blender repository commit and the full, explicitly selected
  recomp commit. The recomp checkout must be clean and its `HEAD` must equal
  that exact pin throughout the tests. Do not change the recomp checkout as
  part of this procedure.
- The source checkout must be committed and clean. Use Python 3.11 or newer
  and exactly Blender **5.2.2**. The manifest's `5.2.0` minimum is a
  compatibility declaration, not a substitute for the pinned release tests.
- **Blocking corpus prerequisite:** establish and run reproducible checks
  against the complete applicable owned private corpus for this source and
  pinned recomp commit. Record the commands, profiles, aggregate counts,
  hashes, stable rejection reasons, and passing results without recording or
  copying retail payloads. The character snapshot above is generated and
  checked, but does not cover every applicable format. Its `complete` field
  describes discovery and classification, not release acceptance. Do not
  invent missing gates, use representative fixtures as a substitute, or
  release until the remaining complete scope, acceptance criteria, and
  approved baselines exist and pass against clean pinned inputs.
- Follow the recomp's `docs/BLENDER-MODDING.md` for evidence labels, content
  boundaries, and all applicable gates. No exporter is enabled; this process
  does not establish writer, receipt, staging, or in-game validation.

## Future command sequence

Run these commands in order on the local Windows development machine, only
after selecting and recording the exact recomp pin and verifying version
uniqueness. Replace the angle-bracketed paths and recomp pin in step 1 with
local values, keeping the quotes; the checks intentionally fail if the pin
remains a placeholder. Run the later blocks in the same PowerShell session.
Do not execute Blender during a packaging-only CI run.

### 1. Identify clean, pinned inputs

```powershell
$ErrorActionPreference = 'Stop'
Set-Location '<addon-source-checkout>'
$Blender = '<Blender-5.2.2-executable>'
$BundledPython = '<Blender-5.2.2-bundled-python>'
$Recomp = '<recomp-checkout>'
$PinnedRecomp = '<REPLACE_WITH_EXACT_40_HEX_COMMIT>'
function Assert-NativeSuccess([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed: exit $LASTEXITCODE" }
}
if ($PinnedRecomp -notmatch '^[0-9a-f]{40}$') {
    throw 'Set the exact lowercase 40-hex recomp commit before continuing'
}
$SourceCommit = & git --no-pager rev-parse --verify HEAD
Assert-NativeSuccess 'Source commit'
$SourceDirty = @(& git --no-pager status --porcelain=v1 --untracked-files=normal)
Assert-NativeSuccess 'Source status'
if ($SourceDirty.Count) { throw 'Source checkout is not clean' }
$RecompCommit = & git --no-pager -C $Recomp rev-parse --verify HEAD
Assert-NativeSuccess 'Recomp commit'
if ($RecompCommit -cne $PinnedRecomp) { throw 'Recomp HEAD differs from the pin' }
$RecompDirty = @(& git --no-pager -C $Recomp status --porcelain=v1 --untracked-files=normal)
Assert-NativeSuccess 'Recomp status'
if ($RecompDirty.Count) { throw 'Recomp checkout is not clean' }
$Version = & python -B -c 'import tomllib; from pathlib import Path; print(tomllib.loads(Path("blender_manifest.toml").read_text(encoding="utf-8"))["version"])'
Assert-NativeSuccess 'Read version'
$Candidate = Join-Path (Get-Location) "dist\n3_asset_tools-$Version-ci-candidate.zip"
$ReleaseZip = Join-Path (Get-Location) "dist\n3_asset_tools-$Version.zip"
$HashFile = Join-Path (Get-Location) "dist\n3_asset_tools-$Version.sha256"
if ((Test-Path -LiteralPath $ReleaseZip) -or (Test-Path -LiteralPath $HashFile)) {
    throw 'Release version or hash record already exists; never overwrite it'
}
if (Test-Path -LiteralPath $Candidate) {
    throw 'Remove only the disposable local CI candidate before regenerating it'
}
Write-Host "Source=$SourceCommit Recomp=$RecompCommit Version=$Version"
```

Expected: no error and `Source=<40-hex source commit> Recomp=<40-hex pin> Version=0.14.1`
on one line for the current candidate. Both checkouts must be clean, the full
recomp pin must match, and no candidate ZIP, release ZIP, or hash record may
already exist at the selected paths. Also check the independent local release
history for deleted or otherwise completed versions; this manual uniqueness
check is not performed by the commands.

### 2. Run the required corpus gate

This is an intentional, non-bypassable placeholder, not a runnable report:

```powershell
throw 'BLOCKED: establish and pass all complete applicable private-corpus gates before release'
```

The existing `tools\character_corpus_report.py` command can contribute
aggregate character and selected attachment evidence; its options and limits
are described in [the format notes](FORMATS.md). It is not a substitute for
the other applicable format gates. Its reviewed snapshot and exact reproducible
comparison are recorded above, but must be rerun against the eventual clean
release pin. Once the remaining scope and acceptance criteria are established,
replace the placeholder with the exact command sequence and documented
expected output. Record the approved aggregate-only results and the exact
source and recomp commits. A packaging success must never be treated as this
result.

### 3. Pure-Python and CI-candidate checks

After the corpus prerequisite is actually satisfied:

```powershell
$PythonScratch = Join-Path (Get-Location) 'dist\release-python-scratch'
New-Item -ItemType Directory -Path $PythonScratch -Force | Out-Null
$env:TMP = $PythonScratch; $env:TEMP = $PythonScratch; $env:TMPDIR = $PythonScratch
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPYCACHEPREFIX = Join-Path (Get-Location) 'dist\release-python-pycache'
python -B -m compileall -q __init__.py n3_blender tools tests
Assert-NativeSuccess 'Python compilation'
python -B -m unittest discover -s tests
Assert-NativeSuccess 'Unit tests'
& $BundledPython -B -m unittest discover -s tests
Assert-NativeSuccess 'Bundled Python unit tests (without Blender)'
python -B tools\check_manifest.py
Assert-NativeSuccess 'Manifest check'
python -B tools\check_consistency.py --recomp-root $Recomp
Assert-NativeSuccess 'Repository and recomp consistency'
python -B tools\build_ci_archive.py
Assert-NativeSuccess 'CI candidate build'
python -B tools\check_extension_archive.py $Candidate
Assert-NativeSuccess 'CI candidate archive check'
```

Expected: compilation is silent on success and each test run ends with
`Ran <suite count> tests in <seconds>s` and `OK` (316 tests at the recorded
hosted commit; 456 per interpreter in the latest local lane; the count can
change with the suite). For the current manifest:

- `Manifest OK: n3_asset_tools 0.14.1; 46 archive files including the implicit manifest`
- `OK: add-on links, version, read-only claims, and nine import registrations`
  and `OK: recomp baseline parity and authoritative receipt schema`
- `CI candidate OK (not a release): <local candidate path>; SHA-256 <hash>`
- `Archive OK: 46 files match the source; SHA-256 <same candidate hash>`

The paths and hashes are produced locally, not literal output placeholders.
No unexpected member, link, encrypted file, CRC failure, or byte mismatch is
acceptable. The candidate must remain local.

### 4. Blender source/save-reopen, ZIP build, archive check, and isolated install

These commands use the variables established in step 1. Run each block in
order in the same PowerShell session; stop on any error. The wrapper rejects
any Blender other than 5.2.2, supplies `--background --factory-startup
--python-exit-code 1`, clears Python overrides, and puts all Blender user
resources, extensions, and scratch files in an isolated profile under ignored
`dist/`. It removes only the profile it created. Each wrapper command reports
`Manifest OK: n3_asset_tools 0.14.1; 46 archive files including the implicit manifest`
and `Using Blender 5.2.2 with an isolated profile`, in addition to its
step-specific markers below.

#### Source smoke and save/reopen

```powershell
& .\tools\test_blender.ps1 -BlenderPath $Blender
```

Expected: no error, `Using Blender 5.2.2 with an isolated profile`,
`N3 operator contract passed: 9 imports, 0 exports`,
`N3 Blender smoke test passed`, and `N3 source and save/reopen gate passed`.
This checks the synthetic source import and save/reopen regression.

#### Blender ZIP build

```powershell
& .\tools\test_blender.ps1 -BlenderPath $Blender -BuildArchive
```

Expected: no error, `Archive OK: 46 files match the source; SHA-256 <release hash>`,
and `Blender ZIP build and source/archive check passed: <local release ZIP path>`.
The wrapper refuses to overwrite an existing versioned ZIP.

#### Explicit archive check

```powershell
python -B tools\check_extension_archive.py $ReleaseZip
Assert-NativeSuccess 'Final release archive check'
```

Expected: exit `0` and `Archive OK: 46 files match the source; SHA-256 <same release hash>`.

#### Isolated install and save/reopen

```powershell
& .\tools\test_blender.ps1 -BlenderPath $Blender -ArchivePath $ReleaseZip
```

Expected: no error; the initial archive check reports the same 46 files and
release hash; `N3 operator contract passed: 9 imports, 0 exports` appears
twice; and the final marker is
`N3 isolated ZIP install, synthetic import, and save/reopen gate passed`.
The wrapper installs and enables the ZIP in a new isolated local repository,
verifies installed bytes and module paths, and imports/saves/reopens a
synthetic model.

Every command must complete successfully; a CI-candidate result or running
Blender's bundled Python executable without Blender is not a substitute. All
three commands must be rerun as the release sequence on clean pinned inputs.
The synthetic source smoke passed on the integration changes; no
`0.14.1` Blender-built release ZIP or isolated install is claimed.

### 5. Recheck inputs and record SHA-256

```powershell
$SourceHeadAfter = & git --no-pager rev-parse --verify HEAD
Assert-NativeSuccess 'Final source commit'
$SourceDirtyAfter = @(& git --no-pager status --porcelain=v1 --untracked-files=normal)
Assert-NativeSuccess 'Final source status'
$RecompHeadAfter = & git --no-pager -C $Recomp rev-parse --verify HEAD
Assert-NativeSuccess 'Final recomp commit'
$RecompDirtyAfter = @(& git --no-pager -C $Recomp status --porcelain=v1 --untracked-files=normal)
Assert-NativeSuccess 'Final recomp status'
if ($SourceHeadAfter -cne $SourceCommit -or $SourceDirtyAfter.Count -or
    $RecompHeadAfter -cne $PinnedRecomp -or $RecompDirtyAfter.Count) {
    throw 'Inputs changed while running the release gates'
}
$CandidateHash = (Get-FileHash -LiteralPath $Candidate -Algorithm SHA256).Hash.ToLowerInvariant()
$ReleaseHash = (Get-FileHash -LiteralPath $ReleaseZip -Algorithm SHA256).Hash.ToLowerInvariant()
$hashStream = [System.IO.File]::Open($HashFile, [System.IO.FileMode]::CreateNew)
$hashWriter = [System.IO.StreamWriter]::new($hashStream, [System.Text.UTF8Encoding]::new($false))
try {
    $hashWriter.WriteLine("$ReleaseHash  $([System.IO.Path]::GetFileName($ReleaseZip))")
}
finally {
    $hashWriter.Dispose()
}
Write-Host "Candidate SHA-256: $CandidateHash"
Write-Host "Release SHA-256:   $ReleaseHash"
Write-Host "Local hash record: $HashFile"
```

Expected: the commits and clean states are unchanged, the release ZIP still
matches source, and a new local `.sha256` record contains the release ZIP's
SHA-256 and filename. The Blender ZIP and CI candidate need not have identical
ZIP container bytes; each member must match the source. Keep a local release
record with the version, source commit, full recomp pin, Blender 5.2.2, corpus
report and aggregate result, test and gate results, both archive hashes, and
the release ZIP filename. A changed hash or missing evidence means the release
is not accepted; never silently replace the versioned artifact.
