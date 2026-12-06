# Local release candidate contract

SubarrX retains the Bazarr/Bazarr+ source history, GPL-3.0 and upstream notices.
The local candidate uses the unchanged LavX 2.7.2 runtime pinned in
`subarrx.Dockerfile`, and the application tree from the reviewed SubarrX
commit. The frontend must be the verified UI artifact from Standard CI for
the same pull request with an equivalent merge tree, or the successful exact
main push CI of that reviewed PR's actual merge commit (explicit mode below). The internal application
version remains 2.7.2 for compatibility. The image label and the stamped
package_info identify the SubarrX release candidate. The original source
archive remains unchanged; the generated package_info is included in the
build-context file hashes.

## Prepare and build (local only)

Prerequisites: Git, Python 3, authenticated gh CLI with read access to Actions,
and Docker for the optional build. Run from a trusted clone of SubarrX.

```text
python release/prepare.py --head FULL_COMMIT --pr PR_NUMBER --run CI_RUN --artifact UI_ARTIFACT_ID --version 1.0.0-rc.2 --created UTC_ISO_TIMESTAMP --output NEW_EMPTY_PATH --build
```

For a reviewed PR already merged into main, fetch main and use the explicit
main-CI mode with the reviewed PR head (not the merge SHA) and the main push
run/artifact IDs:

    git fetch origin main
    python release/prepare.py --main-ci --head REVIEWED_PR_HEAD --pr PR_NUMBER --run MAIN_PUSH_CI_RUN --artifact MAIN_UI_ARTIFACT_ID --version 1.0.0-rc.10 --created UTC_ISO_TIMESTAMP --output NEW_EMPTY_PATH --build

This mode requires the closed merged PR into this repository's main, its
actual two-parent merge (reviewed head and base), identical source tree,
local merge ancestry in current main, and exact successful push CI from
this repository/main at that merge commit. The UI artifact must belong
to that run, repository, branch and merge SHA, and pass the existing ZIP
digest and extraction checks. Both modes require completed successful
Standard CI and a successful frontend build. The original PR mode still
requires its explicit PR association; main-CI mode is never an automatic
fallback. No arbitrary push, manual dispatch, unrelated PR or different
tree is accepted. Review and deployment authorization remain external
gates; this tool does not authorize either. Provenance records CI mode,
CI head and reviewed PR separately from source HEAD.

Omit `--build` to prepare and verify the context without building an image.
The script verifies PR and CI identity, merge-tree equivalence, the successful
frontend build and the downloaded UI ZIP digest. It archives the full tracked
source tree, including frontend sources and the versioned release recipe, and
records gitlinks, file SHA-256 values, source/UI archive hashes and provenance.
The output directory must not exist. Preserve it privately until review;
it contains only repository and CI inputs, never production configuration.

Reproduction means the same source, frontend bytes, runtime and build inputs;
Docker metadata and compression may prevent identical image IDs. Record the
actual local image identity and verify its contents and runtime separately.
A failed Standard CI does not become a pass by creating an image. This tool
does not merge, tag Git, publish or deploy.

## Corresponding source and publication gate

Before public distribution, retain the full source archive and build recipe
for the exact release, license and notices, dependency and submodule source
references pinned by the source tree, and upstream runtime source at
https://github.com/LavX/bazarr/tree/76528c2fb9173442c827405b351f6baaecb37578.
No submodule source is compiled by this local overlay build. Review the full
runtime dependency/license/source closure and SBOM before publication; the
local archive alone is not an assertion that all distribution obligations
are satisfied.

Do not push upstream-style `v*` tags or dispatch inherited publishing
workflows. The master mirror still contains original workflow definitions.
No publication is authorized by this contract. A future release workflow
must target only SubarrX, use an explicit reviewed release identity, and
have an independent approval gate.
