# coding=utf-8
from __future__ import annotations

import logging
import os
import json
import sys

from pathlib import Path

from subliminal.video import Episode, Movie
from subliminal_patch.extensions import provider_registry
from subliminal_patch.providers import Provider

from .manifest import ManifestValidationError, validate_manifest
from .migration import (
    MIGRATED_BUILT_IN_PROVIDER_IDS,
    RETIRED_BUILT_IN_PROVIDER_IDS,
    can_shadow_built_in_provider,
    validation_built_in_provider_ids,
)
from .protocol import (
    ansi2_local_release_evidence, ansi2_source_release_evidence, candidate_from_worker,
    language_to_payload, video_to_payload, worker_download_to_content,
)
from .state import active_installations, provider_hub_dir
from . import runtime_status
from .worker import ProviderWorkerClient, RequestNotAdmitted, WorkerBusy, WorkerError, worker_command

logger = logging.getLogger(__name__)

_REGISTERED_PROVIDER_HUB_IDS: set[str] = set()
_MAX_WORKER_REQUEST_TIMEOUT = 86400.0
_HOST_TIMEOUT_MARGIN_SECONDS = 30.0
_DEFAULT_GLOBAL_WORKER_TIMEOUT = 120.0
_ANSI2_SHARED_PACING_VERSIONS = ("0.1.20", "0.1.21")
_ANSI2_ANIME_RUNTIME_VERSIONS = ("0.1.16", "0.1.17") + _ANSI2_SHARED_PACING_VERSIONS


def _coerce_timeout(value):
    try:
        timeout = float(value)
    except (TypeError, ValueError):
        return None
    if timeout <= 0:
        return None
    return timeout


def _consume_runtime_events(provider_id, result, request_generation,
                            request_configuration_generation):
    result_generation = getattr(result, "status_generation", None)
    result_configuration_generation = getattr(
        result, "status_configuration_generation", None
    )
    if (
        type(result_generation) is int
        and type(result_configuration_generation) is int
        and result_configuration_generation == request_configuration_generation
    ):
        request_generation = result_generation
    runtime_status.consume(
        provider_id,
        getattr(result, "events", []),
        expected_generation=request_generation,
    )


def _global_worker_timeout():
    """Backstop host-side worker deadline from settings, with a defensive fallback.

    Runs host-side, so app.config is importable. Falls back to the built-in
    default if settings are unavailable or the value is missing/invalid."""
    try:
        from app.config import settings
        value = _coerce_timeout(getattr(settings.general, "provider_hub_worker_timeout", None))
    except Exception:
        return _DEFAULT_GLOBAL_WORKER_TIMEOUT
    return value or _DEFAULT_GLOBAL_WORKER_TIMEOUT


def _ansi2_shared_state_dir():
    """One host-owned, persistent state scope for every supported ANSI2 pacing worker.

    Never place mutable request state in an immutable provider bundle. Do not
    fall back to per-worker state if this scope cannot be provisioned.
    """
    path = provider_hub_dir().absolute() / "ansi2-runtime"
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        if path.is_symlink() or not path.is_dir():
            raise OSError("invalid state directory")
        if os.name == "posix":
            info = path.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise OSError("insecure state directory")
    except OSError as error:
        raise WorkerError("ANSI2 shared state directory unavailable") from error
    return str(path)


class HubProxyProvider(Provider):
    provider_name = "providerhub"
    languages = set()
    video_types = (Episode, Movie)
    subtitle_class = None
    #: Set by the pool that owns this instance: a callable answering whether
    #: the pool may still call this provider. Searches and downloads recheck it
    #: once they get their turn on the worker; None sends them ungated.
    admit = None

    def __init__(self, timeout=None, worker_client=None, **config):
        # An explicit per-instance timeout override is optional; when absent the
        # global default backstop (see _request_timeout) applies instead of a
        # hardcoded value.
        self.timeout = _coerce_timeout(timeout)
        self.worker_client = worker_client or getattr(self.__class__, "worker_client", None)
        self.config = config

    def initialize(self):
        return True

    def terminate(self):
        if self.worker_client:
            self.worker_client.stop()

    def outcome_recorded(self):
        """Called by the pool once the outcome of a call is recorded, so the
        next queued request rechecks admission against it."""
        recorded = getattr(self.worker_client, "outcome_recorded", None)
        if recorded is not None:
            recorded()

    def _gated_request(self, op, request, timeout):
        # The worker cannot raise what the pool catches, so its two refusals
        # are translated here. Imported late: some suites stub subliminal_patch.
        try:
            if self.admit is None:
                return self._worker().request(op, request, timeout=timeout)
            return self._worker().request(op, request, timeout=timeout, admit=self.admit)
        except RequestNotAdmitted as error:
            from subliminal_patch.core import ProviderExcludedWhileQueuedError
            raise ProviderExcludedWhileQueuedError(self.provider_name) from error
        except WorkerBusy as error:
            from subliminal_patch.core import ProviderBusyError
            raise ProviderBusyError(self.provider_name) from error
        except WorkerError as error:
            # Only the reviewed ANSI2 ABI may report a local pacing deferral.
            # Other worker failures (including state corruption and transport)
            # retain the existing failure/backoff semantics.
            if (self.provider_name == "ansi2"
                    and getattr(getattr(self, "manifest", None), "version", None) in _ANSI2_SHARED_PACING_VERSIONS
                    and op in ("search", "download", "download_anime_verified")
                    and error.code == "provider"
                    and error.remote_class_name == "PacingBusy"):
                from subliminal_patch.core import ProviderBusyError
                raise ProviderBusyError(self.provider_name) from error
            raise

    @classmethod
    def check(cls, video):
        return isinstance(video, cls.video_types)

    def _supports_anime_runtime(self):
        return (self.provider_name == "ansi2"
                and getattr(getattr(self, "manifest", None), "version", None) in _ANSI2_ANIME_RUNTIME_VERSIONS)

    def _worker(self):
        if self.worker_client:
            return self.worker_client
        bundle_path = getattr(self.__class__, "bundle_path", None)
        python_path = getattr(self.__class__, "python_path", None) or sys.executable
        manifest_json = getattr(self.__class__, "manifest_json", None)
        if bundle_path and manifest_json:
            runner = Path(__file__).with_name("worker_runner.py")
            env = {
                "BAZARR_PROVIDER_HUB_BUNDLE": str(bundle_path),
                "BAZARR_PROVIDER_HUB_MANIFEST": manifest_json,
            }
            if (self.provider_name == "ansi2"
                    and getattr(getattr(self, "manifest", None), "version", None) in _ANSI2_SHARED_PACING_VERSIONS):
                env["SUBARRX_ANSI2_STATE_DIR"] = _ansi2_shared_state_dir()
            if self._supports_anime_runtime() and os.environ.get("SUBARRX_ANIME_RESOLVER_ENABLED") == "1":
                env["BAZARR_PROVIDER_HUB_ANIME_RUNTIME"] = "1"
            self.worker_client = ProviderWorkerClient(
                worker_command(python_path, runner),
                cwd=bundle_path,
                env=env,
                provider_id=self.provider_name,
            )
            return self.worker_client
        raise WorkerError("Provider Hub worker is not configured")

    def _request_timeout(self):
        # The host deadline must never fire before the worker's own per-operation
        # timeout, or a long transcription is killed regardless of the user's
        # settings (issue: WhisperAI and 30 second worker timeout). Derive the
        # deadline from every timeout the plugin config declares. A margin is
        # added on top so a single-operation worker reaches its own timeout and
        # returns a clean error before the host read-wall kills the subprocess.
        # (A multi-phase worker, e.g. whisper's extract-then-transcribe, can
        # still exceed the host wall; each phase is bounded by the worker's own
        # per-phase timeout, so this is an accepted limitation, not a hard-kill
        # regression of the 30s bug.) The plugin-declared value is clamped to the
        # maximum BEFORE the margin is added so the margin survives at the cap,
        # then floored by the global default backstop.
        declared = []
        explicit = _coerce_timeout(self.timeout)
        if explicit is not None:
            declared.append(explicit)
        for key in ("worker_timeout", "timeout_seconds", "timeout"):
            value = _coerce_timeout(self.config.get(key))
            if value is not None:
                declared.append(value)
        for key, raw in self.config.items():
            if key.endswith("_timeout_seconds"):
                value = _coerce_timeout(raw)
                if value is not None:
                    declared.append(value)

        global_default = _global_worker_timeout()
        if not declared:
            return global_default
        base = min(max(declared), _MAX_WORKER_REQUEST_TIMEOUT)
        return max(base + _HOST_TIMEOUT_MARGIN_SECONDS, global_default)

    def probe_anime(self, video, languages, hint):
        """Explicit read-only pilot; never enter the subtitle scoring/download pool.

        Run on an isolated worker instance, not a shared pool worker with an
        admission latch. The regular search and download paths are unchanged.
        """
        from .protocol import anime_probe_result

        if self.admit is not None:
            raise ValueError("anime probe requires an isolated worker")
        payload = video_to_payload(video, anime_search_hint=hint)
        if "anime_search_hint" not in payload:
            return {"status": "UNSUPPORTED", "anime_id": None, "detail_count": 0}
        result = self._worker().request("probe_anime", {
            "provider": self.provider_name, "config": self.config, "video": payload,
            "languages": [language_to_payload(item) for item in languages],
        }, timeout=min(90.0, self._request_timeout()))
        return anime_probe_result(result.payload)

    def list_subtitles(self, video, languages, *, anime_search_hint=None):
        # Explicit hints are diagnostic; ordinary calls resolve through the host.
        if anime_search_hint is not None and (self.admit is not None or self.provider_name != "ansi2"):
            raise ValueError("anime hint listing requires an isolated ANSI2 worker")
        runtime_context = None
        if anime_search_hint is None and self._supports_anime_runtime() and isinstance(video, Episode):
            from anime.runtime import configured_runtime, manual_map_blocks_hint, owner_key

            runtime = configured_runtime()
            if (runtime is not None and owner_key(video) is not None
                    and not manual_map_blocks_hint(self.config, video)):
                context = runtime.resolve(video)
                if runtime.verify(context):
                    runtime_context = context
                    anime_search_hint = context.hint
        timeout = self._request_timeout()
        status_generation = runtime_status.generation(self.provider_name)
        status_configuration_generation = runtime_status.configuration_generation(
            self.provider_name
        )
        request = {
            "provider": self.provider_name,
            "config": self.config,
            "video": video_to_payload(video, anime_search_hint=anime_search_hint),
            "languages": [language_to_payload(item) for item in languages],
        }
        result = self._gated_request("search", request, timeout)
        _consume_runtime_events(
            self.provider_name,
            result,
            status_generation,
            status_configuration_generation,
        )
        subtitles = []
        collect_release_evidence = (
            self.provider_name == "ansi2"
            and getattr(getattr(self, "manifest", None), "version", None) == "0.1.21"
            and isinstance(video, Episode)
        )
        local_release = ansi2_local_release_evidence(video) if collect_release_evidence else None
        for item in result.payload.get("candidates", []):
            subtitle = candidate_from_worker(self.provider_name, item)
            if self.provider_name == "ansi2" and subtitle.provider_payload.get("schema") == 3:
                # Runtime candidates carry a separate host-owned verified context.
                sent_hint = request["video"].get("anime_search_hint")
                if (sent_hint is None or subtitle.provider_payload.get("hint") != sent_hint
                        or subtitle.provider_payload.get("purpose") != "search_only"):
                    continue
                if runtime_context is not None:
                    subtitle._anime_runtime_owner = owner_key(video)
                    subtitle._anime_runtime_hint = runtime_context.hint
                    subtitle._anime_runtime_official = runtime_context.official
                    subtitle._anime_runtime_selection = tuple(
                        subtitle.provider_payload.get(k)
                        for k in ("subtitle_id", "file_id", "detail_url", "anime_url"))
            # Request context belongs to this candidate, separate from provider
            # display metadata and opaque payloads used for scoring and download.
            subtitle._requested_archive_context = {
                "season": request["video"]["season"],
                "episode": request["video"]["episode"],
                "absolute_episode": request["video"]["absolute_episode"],
            }
            if collect_release_evidence:
                # Separate source declarations from host filename observations.
                # Neither changes scoring or the authoritative download binding.
                subtitle._ansi2_release_evidence = {
                    "local": dict(local_release),
                    "source": ansi2_source_release_evidence(item),
                }
            subtitles.append(subtitle)
        return subtitles

    def download_subtitle(self, subtitle):
        verified_video = None
        if self.provider_name == "ansi2" and subtitle.provider_payload.get("schema") == 3:
            from anime.runtime import configured_runtime
            from subliminal_patch.exceptions import SubtitleCandidateRejected

            runtime = configured_runtime() if self._supports_anime_runtime() else None
            key = getattr(subtitle, "_anime_runtime_owner", None)
            hint = getattr(subtitle, "_anime_runtime_hint", None)
            official = getattr(subtitle, "_anime_runtime_official", None)
            selection = getattr(subtitle, "_anime_runtime_selection", None)
            current = tuple(subtitle.provider_payload.get(k)
                            for k in ("subtitle_id", "file_id", "detail_url", "anime_url"))
            if runtime is None or key is None or hint is None or official is None or selection != current:
                raise SubtitleCandidateRejected("ANSI2 search-only candidate is not approved for download")
            context = runtime.revalidate(key, hint, official)
            if context is None:
                raise SubtitleCandidateRejected("ANSI2 episode mapping no longer verified")
            verified_video = {"kind": "episode", "series_tvdb_id": hint.tvdb_series_id,
                              "season": hint.season, "episode": hint.episode}
            verified_video["anime_search_hint"] = hint.for_video(verified_video)
            if (subtitle.provider_payload.get("hint") != verified_video["anime_search_hint"]
                    or subtitle.provider_payload.get("purpose") != "search_only"):
                raise SubtitleCandidateRejected("ANSI2 selected candidate binding changed")
        timeout = self._request_timeout()
        status_generation = runtime_status.generation(self.provider_name)
        status_configuration_generation = runtime_status.configuration_generation(
            self.provider_name
        )
        request = {
            "provider": self.provider_name,
            "provider_payload": subtitle.provider_payload,
            "language": language_to_payload(subtitle.language),
            "config": self.config,
        }
        op = "download"
        if verified_video is not None:
            op = "download_anime_verified"
            request["video"] = verified_video
        try:
            result = self._gated_request(op, request, timeout)
        except WorkerError as error:
            # Candidate rejection is a download result, not a provider outage.
            # Older AnimeSubInfo bundles report an empty archive as ValueError
            # instead of the explicit candidate-rejection semantic class.
            # Keep this compatibility case exact; other provider/transport
            # errors must retain the existing failure and backoff behavior.
            if error.code == "provider" and (
                error.remote_class_name == "SubtitleCandidateRejected"
                or (verified_video is not None and error.remote_class_name == "ValueError")
                or (
                    self.provider_name == "animesubinfo"
                    and error.remote_class_name == "ValueError"
                    and str(error) == "animesubinfo archive contains no supported subtitle files"
                )
            ):
                from subliminal_patch.exceptions import SubtitleCandidateRejected
                raise SubtitleCandidateRejected(
                    "No usable subtitle member; provider=" + self.provider_name
                ) from error
            raise
        _consume_runtime_events(
            self.provider_name,
            result,
            status_generation,
            status_configuration_generation,
        )

        def _select_member_cb(members):
            context = getattr(subtitle, "_requested_archive_context", {})
            selector_payload = {
                "provider": self.provider_name,
                "provider_payload": subtitle.provider_payload,
                "language": language_to_payload(subtitle.language),
                "members": members,
                "season": context.get("season", getattr(subtitle, "season", None)),
                "episode": context.get("episode", getattr(subtitle, "episode", None)),
                "config": self.config,
            }
            if "absolute_episode" in context:
                selector_payload["absolute_episode"] = context["absolute_episode"]
            elif hasattr(subtitle, "absolute_episode"):
                selector_payload["absolute_episode"] = subtitle.absolute_episode
            response = self._worker().select_archive_member(
                selector_payload,
                timeout=timeout,
            )
            return response.payload

        worker_download_to_content(subtitle, result.payload, select_member_cb=_select_member_cb)
        return True


def _languages_from_manifest(manifest):
    import logging
    from subzero.language import Language

    languages = set()
    for code in manifest.languages:
        try:
            languages.add(Language.fromietf(code))
        except Exception:
            try:
                languages.add(Language(code))
            except Exception:
                # A single code babelfish doesn't know (e.g. "cnr") must not drop the
                # whole provider during registration: skip it, keep the valid ones.
                logging.getLogger(__name__).warning(
                    "Provider Hub: skipping unsupported language %r in manifest for %s",
                    code, getattr(manifest, "provider_id", "?"),
                )
    return languages


def _make_provider_class(manifest, worker_client=None, installation=None):
    attrs = {
        "provider_name": manifest.provider_id,
        "languages": _languages_from_manifest(manifest),
        "video_types": tuple(
            item for media in manifest.supported_media
            for item in ((Movie,) if media == "movie" else (Episode,))
        ),
        "manifest": manifest,
        "manifest_json": json.dumps(manifest.raw),
    }
    if worker_client is not None:
        attrs["worker_client"] = worker_client
    if installation is not None:
        if installation.active_path:
            attrs["bundle_path"] = installation.active_path
        if getattr(installation, "python_path", None):
            attrs["python_path"] = installation.python_path
    return type(f"{manifest.provider_id.title().replace('_', '')}HubProvider", (HubProxyProvider,), attrs)


def register_active_provider_classes(installations=None) -> list[str]:
    registered = []
    # Always treat migrated built-in ids as built-in for the shadow gate, even once a
    # hub provider has registered one: otherwise, after the trusted migration registers
    # (adding the id to _REGISTERED_PROVIDER_HUB_IDS and dropping it from the dynamic
    # set), a later UNTRUSTED install of the same id would no longer count as shadowing
    # a built-in and could silently replace the migrated provider.
    #
    # Retired built-in ids are included for the mirror-image reason: their module is
    # gone, so the dynamic set no longer carries them and the gate would otherwise let
    # any plugin claim the freed id.
    built_in_provider_ids = (
        (set(provider_registry.names()) - _REGISTERED_PROVIDER_HUB_IDS)
        | MIGRATED_BUILT_IN_PROVIDER_IDS
        | RETIRED_BUILT_IN_PROVIDER_IDS
    )
    installations = installations if installations is not None else active_installations()

    for installation in installations:
        provider_id = installation.provider_id
        trusted = bool(getattr(installation, "trusted", False))
        shadows_builtin = provider_id in built_in_provider_ids
        if shadows_builtin and not can_shadow_built_in_provider(provider_id, trusted):
            logger.warning("Skipping Provider Hub provider %s because it shadows a built-in provider", provider_id)
            continue
        try:
            manifest = validate_manifest(
                installation.manifest,
                built_in_provider_ids=validation_built_in_provider_ids(
                    provider_id,
                    built_in_provider_ids,
                    trusted,
                ),
            )
        except ManifestValidationError:
            logger.exception("Skipping invalid Provider Hub manifest for %s", provider_id)
            continue

        try:
            provider_cls = _make_provider_class(manifest, installation=installation)
        except Exception:
            # Build the proxy class before touching the registry. If this fails for a
            # provider that shadows a built-in, the built-in must stay in place rather
            # than be left deleted (provider_registry.register overwrites in place, so
            # no explicit delete is needed on the success path).
            logger.exception("Skipping Provider Hub provider %s because its proxy class could not be built", provider_id)
            continue
        provider_registry.register(manifest.provider_id, provider_cls)
        _REGISTERED_PROVIDER_HUB_IDS.add(manifest.provider_id)
        registered.append(manifest.provider_id)

    return registered
