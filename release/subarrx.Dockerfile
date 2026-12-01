# Local, non-publishing release build using the exact upstream 2.7.2 runtime.
FROM ghcr.io/lavx/bazarr@sha256:62da4872e5e37e1fc7837e5a1a5da6672a7296fedb187a45cbd25fd76a356c88
ARG SOURCE_COMMIT
ARG BUILD_DATE
ARG RELEASE_VERSION
LABEL org.opencontainers.image.title="SubarrX" \
      org.opencontainers.image.description="Performance-focused fork of Bazarr and Bazarr+" \
      org.opencontainers.image.source="https://github.com/neoni192-rgb/SubarrX" \
      org.opencontainers.image.url="https://github.com/neoni192-rgb/SubarrX" \
      org.opencontainers.image.vendor="SubarrX contributors" \
      org.opencontainers.image.version="${RELEASE_VERSION}" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.licenses="GPL-3.0"
ENV BAZARR_RELEASES_REPO=neoni192-rgb/SubarrX
RUN rm -rf /app/bazarr/bazarr /app/bazarr/custom_libs /app/bazarr/migrations /app/bazarr/frontend/build
COPY bazarr/ /app/bazarr/bazarr/
COPY custom_libs/ /app/bazarr/custom_libs/
COPY migrations/ /app/bazarr/migrations/
COPY bazarr.py package_info LICENSE NOTICES.md /app/bazarr/
COPY docker/supervisor.py /app/bazarr/docker/supervisor.py
COPY ui/ /app/bazarr/frontend/build/
RUN test -n "$SOURCE_COMMIT" && test -n "$BUILD_DATE" && test -n "$RELEASE_VERSION" \
    && printf '2.7.2\n' > /app/bazarr/VERSION \
    && printf 'commit=%s\ndate=%s\n' "$SOURCE_COMMIT" "$BUILD_DATE" > /app/bazarr/BUILD \
    && test -z "$(find /app \( ! -user root -o -perm /go=w \) -print -quit)"
CMD ["python", "docker/supervisor.py", "--no-update", "--config", "/config"]
