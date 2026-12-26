# Building and publishing the Blender extension ZIP

The source version `0.14.2` is an ungated candidate published only as a
prerelease. Building or publishing the ZIP does not by itself satisfy the
[stable release gates](ROADMAP.md#continuous-integration-and-release).

## Requirements

- Blender 5.2.2
- Python 3.11 or newer available as `python`
- Windows PowerShell
- A checkout of this repository

## Build

From the repository root, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender-5.2.2.exe>' `
  -BuildArchive
```

The wrapper checks the manifest, builds the ZIP with Blender in an isolated
profile, and verifies that the archive contents match the source. It prints
the archive's SHA-256 and a success message. The output is
`dist\n3_asset_tools-<version>.zip`; for the current manifest, that is
`dist\n3_asset_tools-0.14.2.zip`.

The ZIP contains the files listed in `blender_manifest.toml` plus the
manifest itself. The wrapper refuses to overwrite an existing versioned ZIP
or Blender's temporary build file. Do not reuse a completed release version for
different source bytes; update the manifest version before building a changed
release.

## Verify the installed archive

Test the exact ZIP in an isolated Blender profile:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender-5.2.2.exe>' `
  -ArchivePath '.\dist\n3_asset_tools-<version>.zip'
```

The source commit must be pushed before publication. Record the archive
SHA-256, and confirm that the archive check and isolated install both pass.

## Publish a GitHub prerelease

While the stable acceptance gates remain open, publish only as a GitHub
prerelease and attach the exact verified ZIP:

```powershell
gh release create 'v<version>' `
  '.\dist\n3_asset_tools-<version>.zip' `
  --target '<pushed-commit>' `
  --title 'N3 Asset Tools <version>' `
  --notes-file '<release-notes.md>' `
  --prerelease
```

Release notes must identify the archive hash and disclose that visual,
runtime, corpus, writer, staging, and in-game gates remain open as applicable.
Do not publish the candidate as a stable release until the roadmap's stable
release gates pass.
