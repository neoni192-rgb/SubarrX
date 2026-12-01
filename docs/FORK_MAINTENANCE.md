# SubarrX maintenance

SubarrX is based on Bazarr+ by LavX, itself derived from Bazarr. Preserve upstream copyright, source history and license. Evaluate individual upstream changes for applicability before integrating them.

## Branches and releases

- main: stable, verified source.
- develop: next release integration.
- feature branches: targeted changes reviewed through pull requests into develop.
- master: preserved upstream baseline.

SubarrX uses its own 1.0.0 release candidate identifiers. The compatibility version is separate. Follow [local release instructions](../release/README.md) to prepare a reviewed build with its matching CI artifact. No published SubarrX image or public installer is available yet.

Do not dispatch inherited upstream publishing workflows, use upstream release tags as SubarrX releases, or substitute an upstream image for a local SubarrX image.

## Updates

Back up configuration and database, keep the previous image, and follow the migration procedure in the [project README](../README.md). Local candidate containers disable in-app updates. Do not assume database downgrade compatibility.

## References

- [Contribution guide](../CONTRIBUTING.md)
- [CI guide](agents/ci.md)
- [Original source notices](../NOTICES.md)
