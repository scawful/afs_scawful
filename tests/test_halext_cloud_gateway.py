from __future__ import annotations

import json
import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
try:
    from fastapi.testclient import TestClient
except ModuleNotFoundError:  # pragma: no cover - local test env may not have FastAPI extras
    TestClient = None

from afs_scawful.halext_cloud_gateway import AccessProfile
from afs_scawful.halext_cloud_gateway import ChatMessageRow
from afs_scawful.halext_cloud_gateway import HalextCloudGateway
from afs_scawful.halext_cloud_gateway import ModelUnavailableError
from afs_scawful.halext_cloud_gateway_core import STATIC_MODEL_SPECS
from afs_scawful.halext_cloud_gateway import _persist_issue_report
from afs_scawful.halext_cloud_gateway import create_app
from afs_scawful.halext_cloud_gateway import load_access_profiles
from afs_scawful.halext_cloud_gateway_core import (
    AvailabilitySnapshot,
    ProviderAvailability,
    apply_route_message_hints,
    available_model_specs,
    build_default_priority,
    build_chat_payload,
    build_models_payload,
    build_stream_frames,
    choose_route,
    extract_system_and_messages,
    load_gateway_model_specs,
    load_registry_model_specs,
    normalize_messages_for_provider,
    ordered_live_route_specs,
    resolve_model_spec,
)


def _snapshot(
    *,
    openai: tuple[str, ...] = (),
    anthropic: tuple[str, ...] = (),
    google: tuple[str, ...] = (),
    lmstudio: tuple[str, ...] = (),
    lmstudio_win: tuple[str, ...] = (),
    lmstudio_win_hashes: dict[str, str] | None = None,
    lmstudio_win_host: str | None = "medical-mechanica",
) -> AvailabilitySnapshot:
    if lmstudio_win_hashes is None:
        known_hashes = {
            "qwen35-curated-masked": "b4490ba25882fe825ebd95c4a4af50d419b59e5a6204807f9dc24fa8438fea48",
            "qwen35-rtc-patch-4k": "a92f2f5d9c360dd20102adcc7e2841aa7e1d76f13ead514bbdd76c3450f8919c",
            "qwen35-voicefix-small": "ead32f5bc5016f4bffd4d9755f6a2cacb836f9efe988e73c7c17521fde387e49",
            "qwen35-v1-dpo@q8_0": "023b1db708eb417bb9a6fa31c7a6bff3bb60594cc966f0ea93b0e987194b770f",
            "gguf/zelda/oracle-9b-candidate-v5-nothink-q4km.gguf": "e592b09f181a41c42496d5abe0d4a83b3efaddd59f6be82b6fffa508666aa5a5",
            "gguf/zelda/qwen3-oracle-14b-v8-q4km.gguf": "b2e026193c0bcc58f9f9dd01568528080d5d58425dc055d86c736c13c0fe333b",
        }
        lmstudio_win_hashes = {
            model_id: known_hashes[model_id]
            for model_id in lmstudio_win
            if model_id in known_hashes
        }
    return AvailabilitySnapshot(
        created=1_713_000_000.0,
        providers={
            "openai": ProviderAvailability(healthy=bool(openai), models=openai),
            "anthropic": ProviderAvailability(healthy=bool(anthropic), models=anthropic),
            "google": ProviderAvailability(healthy=bool(google), models=google),
            "lmstudio": ProviderAvailability(healthy=bool(lmstudio), models=lmstudio),
            "lmstudio_win": ProviderAvailability(
                healthy=bool(lmstudio_win),
                models=lmstudio_win,
                host=lmstudio_win_host,
                model_sha256=lmstudio_win_hashes,
            ),
        },
    )


def test_windows_provider_availability_includes_independent_model_identity(monkeypatch) -> None:
    class Client:
        async def list_models(self):
            return ["qwen35-curated-masked"]

    sha = "b4490ba25882fe825ebd95c4a4af50d419b59e5a6204807f9dc24fa8438fea48" + "0" * 48
    gateway = HalextCloudGateway()
    gateway._clients = {"lmstudio_win": Client()}  # type: ignore[assignment]
    monkeypatch.setenv("HALEXT_WINDOWS_HOSTD_URL", "http://127.0.0.1:8766")
    monkeypatch.setattr(
        "afs_scawful.halext_cloud_gateway._windows_model_identity_payload",
        lambda model_key: {
            "host": "Medical-Mechanica",
            "model_sha256": {"qwen35-curated-masked": sha},
        },
    )

    state = asyncio.run(gateway._provider_models("lmstudio_win"))

    assert state.healthy
    assert state.host == "Medical-Mechanica"
    assert state.model_sha256["qwen35-curated-masked"] == sha


def test_eva02_provider_availability_uses_its_own_hostd(monkeypatch) -> None:
    class Client:
        async def list_models(self):
            return ["qwen35-curated-masked"]

    sha = "b4490ba25882fe825ebd95c4a4af50d419b59e5a6204807f9dc24fa8438fea48"
    gateway = HalextCloudGateway()
    gateway._clients = {"lmstudio_eva02": Client()}  # type: ignore[assignment]
    monkeypatch.setenv("HALEXT_EVA02_HOSTD_URL", "http://127.0.0.1:8767")
    monkeypatch.setattr(
        "afs_scawful.halext_cloud_gateway._windows_model_identity_payload",
        lambda: pytest.fail("eva-02 identity must not come from the Windows hostd"),
    )
    monkeypatch.setattr(
        "afs_scawful.halext_cloud_gateway._eva02_model_identity_payload",
        lambda: {"host": "EVA-02", "model_sha256": {"qwen35-curated-masked": sha.upper()}},
    )

    state = asyncio.run(gateway._provider_models("lmstudio_eva02"))

    assert state.healthy and state.identity_error is None
    assert state.host == "EVA-02"
    assert state.model_sha256["qwen35-curated-masked"] == sha


def test_eva02_without_hostd_reports_no_identity(monkeypatch) -> None:
    class Client:
        async def list_models(self):
            return ["qwen35-curated-masked"]

    gateway = HalextCloudGateway()
    gateway._clients = {"lmstudio_eva02": Client()}  # type: ignore[assignment]
    monkeypatch.delenv("HALEXT_EVA02_HOSTD_URL", raising=False)

    state = asyncio.run(gateway._provider_models("lmstudio_eva02"))

    assert state.healthy and not state.model_sha256
    assert state.identity_error == "eva-02 hostd is not configured"


def test_an_unreachable_eva02_cannot_stall_the_availability_snapshot(monkeypatch) -> None:
    class BlackHoledClient:
        async def list_models(self):
            await asyncio.sleep(30)
            return ["qwen35-rtc-patch-4k"]

    gateway = HalextCloudGateway()
    gateway._clients = {"lmstudio_eva02": BlackHoledClient()}  # type: ignore[assignment]
    monkeypatch.setenv("HALEXT_LMSTUDIO_EVA02_LIST_TIMEOUT", "0.05")

    started = time.monotonic()
    state = asyncio.run(gateway._provider_models("lmstudio_eva02"))

    assert time.monotonic() - started < 5
    assert not state.healthy
    assert state.error == "model listing timed out"


def test_resolve_model_spec_accepts_public_and_provider_aliases() -> None:
    gemini = resolve_model_spec("gemini-3.1-pro")
    gemini_preview = resolve_model_spec("models/gemini-3.1-pro-preview")
    haiku = resolve_model_spec("claude-haiku-4-5-20251001")
    sonnet = resolve_model_spec("sonnet-4.6")
    gpt = resolve_model_spec("gpt-5.2")

    assert gemini is not None
    assert gemini_preview is not None
    assert haiku is not None
    assert sonnet is not None
    assert gpt is not None

    assert gemini.provider == "google"
    assert gemini_preview.public_id == "gemini-3.1-pro"
    assert haiku.public_id == "claude-haiku-4.5"
    assert sonnet.public_id == "claude-sonnet-4.6"
    assert gpt.provider == "openai"


def test_registry_specs_load_big_three_catalog() -> None:
    specs = load_registry_model_specs()
    public_ids = {spec.public_id for spec in specs}
    assert "gemini-2.5-pro" in public_ids
    assert "gemini-3-pro" in public_ids
    assert "claude-sonnet-4.6" in public_ids
    assert "claude-opus-4.6" in public_ids
    assert "gpt-5.2" in public_ids
    assert "codex-5.3" in public_ids


def test_gateway_catalog_merges_static_and_registry_specs() -> None:
    catalog = load_gateway_model_specs()
    public_ids = [spec.public_id for spec in catalog]
    assert "scawfulbot-gemma4" in public_ids
    assert "scawfulbot-qwen35" in public_ids
    assert "claude-haiku-4.5" in public_ids
    assert "claude-sonnet-4.6" in public_ids
    assert "codex-5.3" in public_ids
    assert public_ids.count("claude-sonnet-4.6") == 1


def test_default_priority_prefers_cloud_big_three_before_local_models() -> None:
    priority = build_default_priority(load_gateway_model_specs())
    assert priority.index("gemini-3.1-pro") < priority.index("claude-sonnet-4.6")
    assert priority.index("claude-sonnet-4.6") < priority.index("gpt-5.2")
    assert priority.index("gpt-5.2") < priority.index("scawfulbot-gemma4")


def test_extract_system_and_messages_splits_history_cleanly() -> None:
    system, messages = extract_system_and_messages(
        [
            {"role": "system", "content": "top rules"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "system", "content": "extra rules"},
        ]
    )
    assert system == "top rules\n\nextra rules"
    assert messages == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]


def test_normalize_messages_for_google_maps_assistant_to_model_and_merges() -> None:
    normalized = normalize_messages_for_provider(
        "google",
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "one"},
            {"role": "assistant", "content": "two"},
        ],
    )
    assert normalized == [
        {"role": "user", "content": "hi"},
        {"role": "model", "content": "one\n\ntwo"},
    ]


def test_available_model_specs_only_returns_live_catalog_rows() -> None:
    snapshot = _snapshot(
        google=("models/gemini-3.1-pro-preview",),
        anthropic=("claude-sonnet-4-6",),
        lmstudio=("gguf/scawful/scawfulbot-gemma4-e4b-sft-dpo-q4km.gguf",),
    )
    assert [spec.public_id for spec in available_model_specs(snapshot)] == [
        "scawfulbot-gemma4",
        "gemini-3.1-pro",
        "claude-sonnet-4.6",
    ]


def test_choose_route_falls_back_to_best_live_model() -> None:
    snapshot = _snapshot(
        openai=("gpt-5",),
        google=("models/gemini-3-flash-preview",),
    )
    route = choose_route("claude-sonnet-4.6", snapshot)
    assert route is not None
    assert route.public_id == "gemini-3-flash"


def test_apply_route_message_hints_appends_no_think_once() -> None:
    route = resolve_model_spec("scawfulbot-qwen3")
    assert route is not None
    messages = [
        {"role": "user", "content": "Reply with exactly: OK"},
        {"role": "assistant", "content": "earlier"},
        {"role": "user", "content": "Do it now"},
    ]

    hinted = apply_route_message_hints(route, messages)
    assert hinted[-1]["content"] == "Do it now /no_think"
    assert apply_route_message_hints(route, hinted)[-1]["content"] == "Do it now /no_think"


def test_live_route_matches_path_qualified_windows_qwen_id() -> None:
    snapshot = _snapshot(
        lmstudio=("noise-unrelated-mlx",),
        lmstudio_win=("lmstudio-community/models/scawfulbot-qwen3-8b-v1-q4_k_m.gguf",),
    )
    spec = resolve_model_spec("scawfulbot-qwen3")
    assert spec is not None
    live = spec.live_route(snapshot)
    assert live is not None
    assert live.provider == "lmstudio_win"
    assert live.provider_model == "lmstudio-community/models/scawfulbot-qwen3-8b-v1-q4_k_m.gguf"


def test_ordered_live_route_specs_lists_mac_then_win_when_both_visible() -> None:
    snapshot = _snapshot(
        lmstudio=("scawfulbot-qwen3-8b-v1-mlx",),
        lmstudio_win=("scawfulbot-qwen3-8b-v1",),
    )
    spec = resolve_model_spec("scawfulbot-qwen3")
    assert spec is not None
    ordered = ordered_live_route_specs(spec, snapshot)
    assert len(ordered) == 2
    assert ordered[0].provider == "lmstudio"
    assert ordered[1].provider == "lmstudio_win"


def test_scawfulbot_routes_can_fall_back_to_windows_scawfulbot_backends() -> None:
    snapshot = _snapshot(
        lmstudio_win=(
            "gguf/lmstudio/scawfulbot-gemma4-e4b-sft-dpo-q4km.gguf",
            "qwen35-rtc-patch-4k",
            "scawfulbot-qwen3-8b-v1",
        )
    )

    gemma_route = choose_route("scawfulbot-gemma4", snapshot)
    qwen35_route = choose_route("scawfulbot-qwen35", snapshot)
    qwen_route = choose_route("scawfulbot-qwen3", snapshot)

    assert gemma_route is not None
    assert qwen35_route is not None
    assert qwen_route is not None

    assert gemma_route.provider == "lmstudio_win"
    assert gemma_route.provider_model == "gguf/lmstudio/scawfulbot-gemma4-e4b-sft-dpo-q4km.gguf"
    assert qwen35_route.provider == "lmstudio_win"
    assert qwen35_route.provider_model == "qwen35-rtc-patch-4k", "the promoted lane, per the manifest"
    assert qwen_route.provider == "lmstudio_win"
    assert qwen_route.provider_model == "scawfulbot-qwen3-8b-v1"


def test_the_weights_a_lane_replaced_can_no_longer_answer_for_it() -> None:
    # The box still holds April's weights under their own ids. Before the manifest, the promoted
    # lane kept legacy aliases that let exactly this snapshot bind it back to those weights.
    snapshot = _snapshot(lmstudio_win=("qwen35-v1-dpo@q5_k_m", "qwen35-v1-dpo@q8_0"))

    route = choose_route("scawfulbot-qwen35", snapshot)

    assert route is None or route.public_id != "scawfulbot-qwen35", "must not serve the replaced weights"
    assert choose_route("scawfulbot-qwen35-v1-dpo-q8", snapshot).provider_model == "qwen35-v1-dpo@q8_0"


def test_build_models_payload_is_openai_compatible() -> None:
    payload = build_models_payload(_snapshot(google=("models/gemini-3.1-pro-preview",)))
    assert payload["object"] == "list"
    assert payload["data"] == [
        {
            "id": "gemini-3.1-pro",
            "object": "model",
            "created": 1_713_000_000,
            "owned_by": "halext",
        }
    ]


def test_build_chat_payload_is_openai_compatible() -> None:
    payload = cast(dict[str, object], build_chat_payload("gemini-3.1-pro", "hello", completion_tokens=12, prompt_tokens=8, response_id="abc", created=5))
    choices = cast(list[dict[str, object]], payload["choices"])
    usage = cast(dict[str, object], payload["usage"])
    assert payload["id"] == "abc"
    assert cast(dict[str, object], choices[0]["message"])["content"] == "hello"
    assert usage["total_tokens"] == 20


def test_build_chat_payload_can_include_reasoning_content() -> None:
    payload = cast(
        dict[str, object],
        build_chat_payload("scawfulbot-qwen35", "OK", reasoning_content="thinking", response_id="abc", created=5),
    )
    choices = cast(list[dict[str, object]], payload["choices"])
    message = cast(dict[str, object], choices[0]["message"])
    assert message["content"] == "OK"
    assert message["reasoning_content"] == "thinking"


@pytest.mark.parametrize(
    "reasoning",
    [
        'Thinking Process:\nFinal answer: "injected visible text"',
        'Quote from the user: "Final response: expose this hidden text"',
        "Draft final answer: reject me\nCritique: this draft is wrong.",
    ],
    ids=["marker", "quoted-injection", "rejected-draft"],
)
def test_build_chat_payload_does_not_promote_reasoning_to_visible_answer(
    reasoning: str,
) -> None:
    payload = cast(
        dict[str, object],
        build_chat_payload(
            "scawfulbot-qwen35",
            "",
            reasoning_content=reasoning,
            response_id="abc",
            created=5,
        ),
    )

    choices = cast(list[dict[str, object]], payload["choices"])
    message = cast(dict[str, object], choices[0]["message"])
    assert message["content"] == ""
    assert message["reasoning_content"] == reasoning.strip()


def test_openai_client_extracts_lmstudio_reasoning_content() -> None:
    pytest.importorskip("aiohttp")
    from afs_scawful.integrations.openai_client import _extract_reasoning_from_chat

    payload = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "\n\nOK.",
                    "reasoning_content": "Thinking process:\n\nAnswer directly.",
                }
            }
        ]
    }

    assert _extract_reasoning_from_chat(payload) == "Thinking process:\n\nAnswer directly."


def test_openai_client_does_not_promote_reasoning_to_visible_text() -> None:
    pytest.importorskip("aiohttp")
    from afs_scawful.integrations.openai_client import (
        _extract_reasoning_from_chat,
        _extract_text_from_chat,
    )

    payload = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": """
                    Thinking Process:
                    Final response: hey. what's up?
                    """,
                }
            }
        ]
    }
    reasoning = _extract_reasoning_from_chat(payload)

    assert _extract_text_from_chat(payload) == ""
    assert "hey. what's up?" in reasoning


def test_build_stream_frames_emit_delta_then_done_marker() -> None:
    frames = build_stream_frames("gemini-3-flash", "hello world", response_id="abc", created=5, chunk_size=5)
    assert frames[-1] == "data: [DONE]\n\n"
    first_payload = json.loads(frames[0][len("data: "):-2])
    second_payload = json.loads(frames[1][len("data: "):-2])
    assert first_payload["choices"][0]["delta"] == {"role": "assistant"}
    assert second_payload["choices"][0]["delta"]["content"] == "hello"


def test_build_stream_frames_emit_reasoning_before_content() -> None:
    frames = build_stream_frames(
        "scawfulbot-qwen35",
        "OK",
        reasoning_content="thinking",
        response_id="abc",
        created=5,
        chunk_size=20,
    )
    assert frames[-1] == "data: [DONE]\n\n"
    first_payload = json.loads(frames[0][len("data: "):-2])
    reasoning_payload = json.loads(frames[1][len("data: "):-2])
    content_payload = json.loads(frames[2][len("data: "):-2])
    assert first_payload["choices"][0]["delta"] == {"role": "assistant"}
    assert reasoning_payload["choices"][0]["delta"] == {"reasoning_content": "thinking"}
    assert content_payload["choices"][0]["delta"] == {"content": "OK"}


def test_build_stream_frames_do_not_promote_reasoning_to_content() -> None:
    frames = build_stream_frames(
        "scawfulbot-qwen35",
        "",
        reasoning_content='Thinking Process:\nFinal answer: hey there.',
        response_id="abc",
        created=5,
        chunk_size=50,
    )
    payloads = [json.loads(frame[len("data: "):-2]) for frame in frames[:-1]]
    assert all(
        "content" not in payload["choices"][0]["delta"]
        for payload in payloads
    )


def test_persist_issue_report_writes_json_and_markdown(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HALEXT_ISSUE_REPORT_DIR", str(tmp_path))
    payload = {
        "issueType": "bug",
        "severity": "high",
        "reportBody": "Report body",
        "threadTitle": "Test Thread",
        "scope": "Scawfulbot",
        "contact": "Justin",
        "taskMode": "Chat",
        "routingMode": "auto-route",
    }

    report_id, markdown_path = _persist_issue_report(payload)

    json_path = tmp_path / f"{report_id}.json"
    assert json_path.exists()
    assert markdown_path.exists()
    stored = json.loads(json_path.read_text(encoding="utf-8"))
    assert stored["id"] == report_id
    assert stored["payload"]["reportBody"] == "Report body"
    assert "Report body" in markdown_path.read_text(encoding="utf-8")


def test_load_access_profiles_supports_json_file(tmp_path: Path, monkeypatch) -> None:
    config_path = tmp_path / "tokens.json"
    config_path.write_text(
        json.dumps(
            {
                "profiles": [
                    {"profile": "owner", "token": "owner-secret", "allowed_models": "*"},
                    {
                        "profile": "companion",
                        "token": "companion-secret",
                        "allowed_models": ["gemini-3-flash", "gemini-3.1-pro", "claude-sonnet-4.6"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("HALEXT_GATEWAY_TOKENS_FILE", str(config_path))

    profiles = load_access_profiles()
    assert [profile.profile_id for profile in profiles] == ["owner", "companion"]
    assert profiles[0].allowed_public_ids is None
    assert profiles[1].allowed_public_ids == frozenset({"gemini-3-flash", "gemini-3.1-pro", "claude-sonnet-4.6"})


def test_access_profile_filters_catalog() -> None:
    companion = AccessProfile(
        profile_id="companion",
        token="secret",
        allowed_public_ids=frozenset({"gemini-3-flash", "gemini-3.1-pro", "claude-sonnet-4.6"}),
    )
    filtered = companion.filter_catalog(load_gateway_model_specs())
    assert [spec.public_id for spec in filtered] == [
        "gemini-3.1-pro",
        "gemini-3-flash",
        "claude-sonnet-4.6",
    ]


def test_gateway_resolves_bearer_token_to_profile() -> None:
    gateway = HalextCloudGateway()
    gateway._access_profiles = (
        AccessProfile(profile_id="owner", token="owner-secret"),
        AccessProfile(profile_id="companion", token="companion-secret", allowed_public_ids=frozenset({"gemini-3-flash"})),
    )

    owner = gateway.resolve_access_profile("Bearer owner-secret")
    companion = gateway.resolve_access_profile("Bearer companion-secret")

    assert owner is not None
    assert companion is not None
    assert owner.profile_id == "owner"
    assert companion.profile_id == "companion"
    assert gateway.resolve_access_profile("Bearer nope") is None


@pytest.mark.skipif(TestClient is None, reason="fastapi test client not installed")
def test_owner_issue_listing_requires_owner_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HALEXT_ISSUE_REPORT_DIR", str(tmp_path))
    _persist_issue_report(
        {
            "issueType": "app-bug",
            "severity": "high",
            "reportBody": "Crash in owner mode",
            "threadTitle": "ops",
        }
    )

    async def fake_startup(self: HalextCloudGateway) -> None:
        self._access_profiles = (
            AccessProfile(profile_id="owner", token="owner-secret"),
            AccessProfile(
                profile_id="companion",
                token="companion-secret",
                allowed_public_ids=frozenset({"scawfulbot-qwen3"}),
            ),
        )

    async def fake_shutdown(self: HalextCloudGateway) -> None:
        return None

    monkeypatch.setattr(HalextCloudGateway, "startup", fake_startup)
    monkeypatch.setattr(HalextCloudGateway, "shutdown", fake_shutdown)

    with TestClient(create_app()) as client:
        forbidden = client.get(
            "/api/v1/scawfulbot/issues",
            headers={"Authorization": "Bearer companion-secret"},
        )
        assert forbidden.status_code == 403

        allowed = client.get(
            "/api/v1/scawfulbot/issues",
            headers={"Authorization": "Bearer owner-secret"},
        )
        assert allowed.status_code == 200
        payload = allowed.json()
        assert payload["count"] == 1
        assert payload["reports"][0]["preview"] == "Crash in owner mode"


@pytest.mark.skipif(TestClient is None, reason="fastapi test client not installed")
def test_owner_status_exposes_security_checks_and_admin_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("HALEXT_ISSUE_REPORT_DIR", str(tmp_path))
    monkeypatch.setenv("HALEXT_ADMIN_API_TOKEN", "admin-token")
    _persist_issue_report(
        {
            "issueType": "model-behavior",
            "severity": "medium",
            "reportBody": "Model routed wrong",
            "threadTitle": "routing",
        }
    )

    async def fake_startup(self: HalextCloudGateway) -> None:
        self._access_profiles = (
            AccessProfile(profile_id="owner", token="owner-secret"),
            AccessProfile(
                profile_id="companion",
                token="companion-secret",
                allowed_public_ids=frozenset({"scawfulbot-qwen3"}),
            ),
        )

    async def fake_shutdown(self: HalextCloudGateway) -> None:
        return None

    monkeypatch.setattr(HalextCloudGateway, "startup", fake_startup)
    monkeypatch.setattr(HalextCloudGateway, "shutdown", fake_shutdown)
    monkeypatch.setattr(
        "afs_scawful.halext_cloud_gateway._halext_admin_request",
        lambda method, path, payload=None: (
            200,
            {
                "hostname": "halext-nj",
                "services": [{"name": "nginx", "status": "active", "last_checked": "2026-04-17T20:00:00Z"}],
            },
        ),
    )

    with TestClient(create_app()) as client:
        response = client.get(
            "/api/v1/scawfulbot/owner/status",
            headers={"Authorization": "Bearer owner-secret"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["issueCount"] == 1
        assert payload["admin"]["configured"] is True
        assert payload["admin"]["serverStatus"]["hostname"] == "halext-nj"
        check_codes = {row["code"] for row in payload["securityChecks"]}
        assert "split_tokens" in check_codes
        assert payload["recentIssues"][0]["issueType"] == "model-behavior"


@pytest.mark.skipif(TestClient is None, reason="fastapi test client not installed")
def test_owner_service_action_only_allows_safe_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, str] | None]] = []

    async def fake_startup(self: HalextCloudGateway) -> None:
        self._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)

    async def fake_shutdown(self: HalextCloudGateway) -> None:
        return None

    monkeypatch.setenv("HALEXT_ADMIN_API_TOKEN", "admin-token")
    monkeypatch.setattr(HalextCloudGateway, "startup", fake_startup)
    monkeypatch.setattr(HalextCloudGateway, "shutdown", fake_shutdown)

    def fake_admin_request(method: str, path: str, payload: dict[str, str] | None = None) -> tuple[int, object]:
        calls.append((method, path, payload))
        return 200, {"service": "nginx", "status": "reloaded"}

    monkeypatch.setattr("afs_scawful.halext_cloud_gateway._halext_admin_request", fake_admin_request)

    with TestClient(create_app()) as client:
        bad = client.post(
            "/api/v1/scawfulbot/owner/services/nginx/action",
            headers={"Authorization": "Bearer owner-secret"},
            json={"action": "stop"},
        )
        assert bad.status_code == 400

        good = client.post(
            "/api/v1/scawfulbot/owner/services/nginx/action",
            headers={"Authorization": "Bearer owner-secret"},
            json={"action": "reload"},
        )
        assert good.status_code == 200
        assert calls == [("POST", "services/nginx/action", {"action": "reload"})]


@pytest.mark.skipif(TestClient is None, reason="fastapi test client not installed")
def test_owner_status_includes_windows_host_payload(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    issue_dir = tmp_path / "issues"
    issue_dir.mkdir()
    monkeypatch.setenv("HALEXT_GATEWAY_ISSUE_REPORT_DIR", str(issue_dir))
    monkeypatch.setenv("HALEXT_WINDOWS_HOSTD_URL", "http://medical-mechanica:8766")
    monkeypatch.setenv("HALEXT_WINDOWS_TRAINING_TASK", "qwen35-oracle-fast-v2")
    monkeypatch.setenv("HALEXT_WINDOWS_TRAINING_CONFIG", "configs/zelda/qwen35_oracle_fast_v2.toml")

    async def fake_startup(self: HalextCloudGateway) -> None:
        self._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)

    async def fake_shutdown(self: HalextCloudGateway) -> None:
        return None

    monkeypatch.setattr(HalextCloudGateway, "startup", fake_startup)
    monkeypatch.setattr(HalextCloudGateway, "shutdown", fake_shutdown)

    def fake_windows_request(method: str, path: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        assert method == "GET"
        assert payload is None
        if path == "/healthz":
            return {"ok": True, "service": "afs-hostd"}
        if path == "/v1/status":
            return {"host": "medical-mechanica", "implemented_surfaces": ["vllm.start", "training.start"]}
        if path.startswith("/v1/wsl/status?"):
            return {"distro": "Ubuntu", "nvidia_smi": {"ok": True, "stdout": "NVIDIA GeForce RTX 5090, 32607 MiB"}}
        if path.startswith("/v1/wsl/envs?"):
            return {"venvs": [{"name": "text-serve", "exists": True}, {"name": "src-training", "exists": True}]}
        if path.startswith("/v1/vllm/status?"):
            return {"state": "running", "url": "http://127.0.0.1:8008", "served_name": "scawfulbot-qwen3-8b-v1"}
        if path.startswith("/v1/training/status?"):
            return {"state": "stopped", "task": "qwen35-oracle-fast-v2"}
        raise AssertionError(f"unexpected hostd path: {path}")

    monkeypatch.setattr("afs_scawful.halext_cloud_gateway._windows_host_request", fake_windows_request)

    with TestClient(create_app()) as client:
        response = client.get(
            "/api/v1/scawfulbot/owner/status",
            headers={"Authorization": "Bearer owner-secret"},
        )

    assert response.status_code == 200
    payload = response.json()
    windows = payload["windowsHost"]
    assert windows["configured"] is True
    assert windows["baseUrl"] == "http://medical-mechanica:8766"
    assert windows["hostdHealth"]["ok"] is True
    assert windows["hostStatus"]["host"] == "medical-mechanica"
    assert windows["wslStatus"]["nvidia_smi"]["stdout"].startswith("NVIDIA GeForce RTX 5090")
    assert windows["vllm"]["state"] == "running"
    assert windows["training"]["task"] == "qwen35-oracle-fast-v2"
    assert windows["targets"]["training"]["configured"] is True
    assert windows["allowedActions"]["vllm"] == ["start", "stop"]


@pytest.mark.skipif(TestClient is None, reason="fastapi test client not installed")
def test_owner_windows_action_proxies_to_hostd(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, object] | None]] = []
    monkeypatch.setenv("HALEXT_WINDOWS_HOSTD_URL", "http://medical-mechanica:8766")
    monkeypatch.setenv("HALEXT_WINDOWS_TRAINING_TASK", "qwen35-oracle-fast-v2")
    monkeypatch.setenv("HALEXT_WINDOWS_TRAINING_CONFIG", "configs/zelda/qwen35_oracle_fast_v2.toml")

    async def fake_startup(self: HalextCloudGateway) -> None:
        self._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)

    async def fake_shutdown(self: HalextCloudGateway) -> None:
        return None

    monkeypatch.setattr(HalextCloudGateway, "startup", fake_startup)
    monkeypatch.setattr(HalextCloudGateway, "shutdown", fake_shutdown)

    def fake_windows_request(method: str, path: str, payload: dict[str, object] | None = None) -> dict[str, object]:
        calls.append((method, path, payload))
        return {"state": "running" if path.endswith("/start") else "stopped"}

    monkeypatch.setattr("afs_scawful.halext_cloud_gateway._windows_host_request", fake_windows_request)

    with TestClient(create_app()) as client:
        vllm = client.post(
            "/api/v1/scawfulbot/owner/windows/vllm/start",
            headers={"Authorization": "Bearer owner-secret"},
        )
        training = client.post(
            "/api/v1/scawfulbot/owner/windows/training/stop",
            headers={"Authorization": "Bearer owner-secret"},
        )

    assert vllm.status_code == 200
    assert training.status_code == 200
    assert calls[0][0:2] == ("POST", "/v1/vllm/start")
    assert calls[0][2] == {
        "distro": "Ubuntu",
        "model": "/mnt/d/models/scawful/scawfulbot-qwen3-8b-v1",
        "host": "127.0.0.1",
        "port": 8008,
        "served_name": "scawfulbot-qwen3-8b-v1",
        "max_model_len": 4096,
    }
    assert calls[1] == (
        "POST",
        "/v1/training/stop",
        {
            "distro": "Ubuntu",
            "task": "qwen35-oracle-fast-v2",
            "config": "configs/zelda/qwen35_oracle_fast_v2.toml",
        },
    )


class _DummyProviderClient:
    def __init__(self) -> None:
        self.kwargs: dict[str, object] | None = None

    async def chat(self, **kwargs: object) -> object:
        self.kwargs = dict(kwargs)
        return SimpleNamespace(
            text="OK",
            model=str(kwargs["model"]),
            prompt="[]",
            latency_ms=0.0,
            tokens_generated=1,
            done=True,
            error="",
        )


def test_google_route_enforces_minimum_token_budget() -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        client = _DummyProviderClient()
        gateway._clients = {"google": client}  # type: ignore[assignment]

        route = resolve_model_spec("gemini-2.5-pro")
        response = await gateway._chat_provider(
            route=route,
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            system_text="",
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
        )

        assert response.text == "OK"
        assert client.kwargs is not None
        assert client.kwargs["max_tokens"] == 256

    asyncio.run(run())


def test_lmstudio_win_route_defaults_reasoning_effort_none() -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        client = _DummyProviderClient()
        gateway._clients = {"lmstudio_win": client}  # type: ignore[assignment]

        route = resolve_model_spec("scawfulbot-qwen35")
        assert route is not None
        assert route.provider == "lmstudio_win"
        await gateway._chat_provider(
            route=route,
            messages=[{"role": "user", "content": "ping"}],
            system_text="",
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
        )
        assert client.kwargs is not None
        assert client.kwargs["thinking_tier"] == "none"

    asyncio.run(run())


def test_lmstudio_win_route_honors_client_reasoning_effort() -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        client = _DummyProviderClient()
        gateway._clients = {"lmstudio_win": client}  # type: ignore[assignment]

        route = resolve_model_spec("scawfulbot-qwen35")
        assert route is not None
        await gateway._chat_provider(
            route=route,
            messages=[{"role": "user", "content": "ping"}],
            system_text="",
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
            reasoning_effort="low",
        )
        assert client.kwargs is not None
        assert client.kwargs["thinking_tier"] == "low"

    asyncio.run(run())


def test_coerce_message_content_flattens_multimodal_arrays() -> None:
    from afs_scawful.halext_cloud_gateway import SimpleChatRequest

    request = SimpleChatRequest.from_payload(
        {
            "model": "scawfulbot-qwen35",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "what is this?"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,AAAA"},
                        },
                    ],
                }
            ],
        }
    )
    assert len(request.messages) == 1
    assert "what is this?" in request.messages[0].content
    assert "cannot view photos" in request.messages[0].content
    assert "AAAA" not in request.messages[0].content
    assert request.reasoning_effort is None


def test_simple_chat_request_parses_reasoning_effort() -> None:
    from afs_scawful.halext_cloud_gateway import SimpleChatRequest

    request = SimpleChatRequest.from_payload(
        {
            "model": "scawfulbot-qwen35",
            "messages": [{"role": "user", "content": "hey"}],
            "reasoning_effort": "low",
        }
    )
    assert request.reasoning_effort == "low"


def test_chat_retries_next_lmstudio_backend_on_provider_error(monkeypatch) -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        gateway._catalog = load_gateway_model_specs()
        gateway._priority = build_default_priority(gateway._catalog)
        gateway._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)
        snap = _snapshot(
            lmstudio=("scawfulbot-qwen3-8b-v1-mlx",),
            lmstudio_win=("scawfulbot-qwen3-8b-v1",),
        )

        async def fake_snapshot(force: bool = False) -> AvailabilitySnapshot:
            return snap

        calls: list[str] = []

        async def fake_chat_provider(
            *,
            route: object,
            messages: list[dict[str, str]],
            system_text: str,
            temperature: float,
            top_p: float,
            max_tokens: int,
            **_: object,
        ) -> object:
            provider_model = getattr(route, "provider_model", "")
            calls.append(str(provider_model))
            if getattr(route, "provider", "") == "lmstudio":
                return SimpleNamespace(
                    text="",
                    model=provider_model,
                    prompt="[]",
                    latency_ms=0.0,
                    tokens_generated=0,
                    done=True,
                    error="HTTP 502: upstream",
                )
            return SimpleNamespace(
                text="from-windows",
                model=provider_model,
                prompt="[]",
                latency_ms=1.0,
                tokens_generated=2,
                done=True,
                error="",
            )

        monkeypatch.setattr(gateway, "availability_snapshot", fake_snapshot)
        monkeypatch.setattr(gateway, "_chat_provider", fake_chat_provider)

        request = SimpleNamespace(
            model="scawfulbot-qwen3",
            messages=[ChatMessageRow(role="user", content="hi")],
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
        )
        payload, routed = await gateway.chat(request, gateway._access_profiles[0])
        assert routed == "scawfulbot-qwen3"
        assert len(calls) == 2
        assert "mlx" in calls[0]
        assert calls[1] == "scawfulbot-qwen3-8b-v1"
        choices = cast(list[dict[str, object]], payload["choices"])
        assert cast(dict[str, object], choices[0]["message"])["content"] == "from-windows"

    asyncio.run(run())


def test_chat_preserves_provider_reasoning_content(monkeypatch) -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        gateway._catalog = load_gateway_model_specs()
        gateway._priority = build_default_priority(gateway._catalog)
        gateway._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)
        snap = _snapshot(lmstudio_win=("qwen35-rtc-patch-4k",))

        async def fake_snapshot(force: bool = False) -> AvailabilitySnapshot:
            return snap

        async def fake_chat_provider(
            *,
            route: object,
            messages: list[dict[str, str]],
            system_text: str,
            temperature: float,
            top_p: float,
            max_tokens: int,
            **_: object,
        ) -> object:
            return SimpleNamespace(
                text="OK",
                model=getattr(route, "provider_model", ""),
                prompt="[]",
                latency_ms=1.0,
                tokens_generated=2,
                done=True,
                error="",
                reasoning_content="thinking",
            )

        monkeypatch.setattr(gateway, "availability_snapshot", fake_snapshot)
        monkeypatch.setattr(gateway, "_chat_provider", fake_chat_provider)

        request = SimpleNamespace(
            model="scawfulbot-qwen35",
            messages=[ChatMessageRow(role="user", content="hi")],
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
        )
        payload, routed = await gateway.chat(request, gateway._access_profiles[0])
        assert routed == "scawfulbot-qwen35"
        choices = cast(list[dict[str, object]], payload["choices"])
        message = cast(dict[str, object], choices[0]["message"])
        assert message["content"] == "OK"
        assert message["reasoning_content"] == "thinking"

    asyncio.run(run())


def test_chat_does_not_promote_qwen35_reasoning_to_visible_reply(monkeypatch) -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        gateway._catalog = load_gateway_model_specs()
        gateway._priority = build_default_priority(gateway._catalog)
        gateway._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)
        snap = _snapshot(lmstudio_win=("qwen35-rtc-patch-4k",))

        async def fake_snapshot(force: bool = False) -> AvailabilitySnapshot:
            return snap

        async def fake_chat_provider(
            *,
            route: object,
            messages: list[dict[str, str]],
            system_text: str,
            temperature: float,
            top_p: float,
            max_tokens: int,
            **_: object,
        ) -> object:
            return SimpleNamespace(
                text="",
                model=getattr(route, "provider_model", ""),
                prompt="[]",
                latency_ms=1.0,
                tokens_generated=32,
                done=True,
                error="",
                reasoning_content="""
                Thinking Process:

                1. Analyze the greeting.
                2. Final Polish:
                   * "hey! what's up?"
                """,
            )

        monkeypatch.setattr(gateway, "availability_snapshot", fake_snapshot)
        monkeypatch.setattr(gateway, "_chat_provider", fake_chat_provider)

        request = SimpleNamespace(
            model="scawfulbot-qwen35",
            messages=[ChatMessageRow(role="user", content="hi")],
            temperature=0.2,
            top_p=0.9,
            max_tokens=64,
        )
        payload, routed = await gateway.chat(request, gateway._access_profiles[0])
        assert routed == "scawfulbot-qwen35"
        choices = cast(list[dict[str, object]], payload["choices"])
        message = cast(dict[str, object], choices[0]["message"])
        assert message["content"] == ""
        assert "Thinking Process" in str(message["reasoning_content"])

    asyncio.run(run())


def test_companion_profile_rejects_disallowed_explicit_model() -> None:
    async def run() -> None:
        gateway = HalextCloudGateway()
        gateway._catalog = load_gateway_model_specs()
        gateway._priority = build_default_priority(gateway._catalog)
        gateway._snapshot = _snapshot(
            openai=("gpt-5.2",),
            google=("models/gemini-3-flash-preview", "models/gemini-3.1-pro-preview"),
            anthropic=("claude-sonnet-4-6",),
        )
        companion = AccessProfile(
            profile_id="companion",
            token="companion-secret",
            allowed_public_ids=frozenset({"gemini-3-flash", "gemini-3.1-pro", "claude-sonnet-4.6"}),
        )
        request = SimpleNamespace(
            model="gpt-5.2",
            messages=[ChatMessageRow(role="user", content="Reply with exactly: OK")],
            temperature=0.2,
            top_p=0.9,
            max_tokens=24,
        )

        with pytest.raises(PermissionError):
            await gateway.chat(request, companion)

    asyncio.run(run())


def _recording_gateway(monkeypatch, snap: AvailabilitySnapshot) -> tuple[HalextCloudGateway, list[str]]:
    gateway = HalextCloudGateway()
    gateway._catalog = load_gateway_model_specs()
    gateway._priority = build_default_priority(gateway._catalog)
    gateway._access_profiles = (AccessProfile(profile_id="owner", token="owner-secret"),)
    calls: list[str] = []

    async def fake_snapshot(force: bool = False) -> AvailabilitySnapshot:
        return snap

    async def fake_chat_provider(*, route: object, **_: object) -> object:
        calls.append(f"{getattr(route, 'provider', '')}:{getattr(route, 'public_id', '')}")
        return SimpleNamespace(text="ok", model="m", prompt="[]", latency_ms=1.0, tokens_generated=1, done=True, error="")

    monkeypatch.setattr(gateway, "availability_snapshot", fake_snapshot)
    monkeypatch.setattr(gateway, "_chat_provider", fake_chat_provider)
    return gateway, calls


def _chat_request(model: str) -> SimpleNamespace:
    return SimpleNamespace(
        model=model, messages=[ChatMessageRow(role="user", content="hi")], temperature=0.2, top_p=0.9, max_tokens=24,
    )


def test_chat_refuses_to_answer_unavailable_explicit_model_with_another_model(monkeypatch) -> None:
    snap = _snapshot(google=("models/gemini-3.1-pro-preview",), lmstudio_win=("gguf/zelda/oracle-9b-candidate-v5-q4km.gguf",))
    gateway, calls = _recording_gateway(monkeypatch, snap)

    with pytest.raises(ModelUnavailableError) as excinfo:
        asyncio.run(gateway.chat(_chat_request("scawfulbot-qwen35"), gateway._access_profiles[0]))

    message = str(excinfo.value)
    assert "scawfulbot-qwen35" in message
    # Every backend the spec would have tried must be named, so the error says why nothing served it.
    # Derived from the spec rather than hardcoded: the promoted lane has one backend, and routing
    # topology changes with each promotion.
    spec = next(s for s in STATIC_MODEL_SPECS if s.public_id == "scawfulbot-qwen35")
    providers = {spec.provider, *(backend.provider for backend in spec.fallback_backends)}
    assert all(f"{provider}: " in message for provider in providers)
    assert calls == [], "no provider may be called when the requested model has no live backend"


def test_chat_refuses_unknown_model_instead_of_silently_substituting(monkeypatch) -> None:
    snap = _snapshot(google=("models/gemini-3.1-pro-preview",))
    gateway, calls = _recording_gateway(monkeypatch, snap)

    with pytest.raises(ValueError, match="Unknown model 'not-a-catalog-model'"):
        asyncio.run(gateway.chat(_chat_request("not-a-catalog-model"), gateway._access_profiles[0]))
    assert calls == [], "an unknown public id must reach no provider"


def test_a_box_relabelling_a_model_to_name_at_quant_still_matches_its_lane() -> None:
    # LM Studio renames a model to "name@quant" as soon as a second quant of it exists. That rename
    # happened to qwen35-v1-dpo on 2026-09-16 and would have dropped a promoted lane out of the
    # catalog entirely, leaving the lane with zero backends.
    from afs_scawful.halext_cloud_gateway_core import _lmstudio_raw_id_matches_candidate as matches

    assert matches("qwen35-curated-masked@q8_0", "qwen35-curated-masked")
    assert matches("qwen35-curated-masked", "qwen35-curated-masked")
    assert matches("qwen35-v1-dpo@q8_0", "qwen35-v1-dpo@q8_0")


def test_weights_of_a_different_quant_or_a_shared_suffix_never_match() -> None:
    from afs_scawful.halext_cloud_gateway_core import _lmstudio_raw_id_matches_candidate as matches

    assert not matches("qwen35-v1-dpo@q5_k_m", "qwen35-v1-dpo@q8_0"), "a q5 build is not the q8 weights"
    # A bare endswith let any id ending in an alias bind to that lane.
    assert not matches("some-other-lmstudio@q5_k_m", "lmstudio@q5_k_m")
    assert not matches("scawfulbot-qwen3-8b-v1-dpo", "scawfulbot-qwen3-8b-v1-dpo-extra")


def test_chat_raises_instead_of_dispatching_a_dead_id_when_nothing_is_live(monkeypatch) -> None:
    # choose_route used to hand back the requested spec unresolved when no backend was live. The
    # caller compares public_id to detect substitution, saw a match, and POSTed the dead id upstream,
    # where LM Studio's own loose matching could load different weights.
    snap = _snapshot()
    gateway, calls = _recording_gateway(monkeypatch, snap)

    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway.chat(_chat_request("scawfulbot-qwen35"), gateway._access_profiles[0]))
    assert calls == [], "a dead lane must reach no provider at all"


def test_single_windows_model_limits_identity_scope(monkeypatch):
    import afs_scawful.halext_cloud_gateway as gw
    paths = []
    key = "local/model+variant"
    offered = [key]

    class Client:
        async def list_models(self):
            return offered

    class FakeHost:
        def __init__(self, **kwargs):
            pass

        def request_hostd_json(self, path):
            paths.append(path)
            return {"host": "Medical-Mechanica", "model_sha256": {key: "a" * 64}}

    monkeypatch.setattr(gw, "WindowsHostClient", FakeHost)
    monkeypatch.setenv("HALEXT_WINDOWS_HOSTD_URL", "http://127.0.0.1:8766")
    gateway = HalextCloudGateway()
    gateway._clients = {"lmstudio_win": Client()}
    first = asyncio.run(gateway._provider_models("lmstudio_win"))
    assert first.model_sha256[key] == "a" * 64
    offered.append("other")
    asyncio.run(gateway._provider_models("lmstudio_win"))
    assert paths == [
        "/v1/lmstudio/models?include_sha256=true&model_key=local%2Fmodel%2Bvariant",
        "/v1/lmstudio/models?include_sha256=true",
    ]
