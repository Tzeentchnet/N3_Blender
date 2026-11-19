# Building the Blender extension ZIP

The source version `0.14.1` is an ungated candidate. Building the ZIP does not
by itself satisfy the [release gates](ROADMAP.md#continuous-integration-and-release).

## Requirements

- Blender 5.2.2
- Python 3.11 or newer available as `python`
- Windows PowerShell
- A checkout of this repository

## Build

From the repository root, run:

```powershell
& .\tools\test_blender.ps1 `
  -BlenderPath '<path-to-blender-5.2.2.exe>' `
  -BuildArchive
```

The wrapper checks the manifest, builds the ZIP with Blender in an isolated
profile, and verifies that the archive contents match the source. It prints
the archive's SHA-256 and a success message. The output is
`dist\n3_asset_tools-<version>.zip`; for the current manifest, that is
`dist\n3_asset_tools-0.14.1.zip`.

The ZIP contains the files listed in `blender_manifest.toml` plus the
manifest itself. The wrapper refuses to overwrite an existing versioned ZIP
or Blender's temporary build file. Do not reuse a completed release version for
different source bytes; update the manifest version before building a changed
release.
