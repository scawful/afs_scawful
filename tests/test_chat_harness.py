from __future__ import annotations

from pathlib import Path

from afs_scawful.chat_harness import ChatModel, ChatRouter, OpenAIClient, _response_label, build_provider, load_chat_registry

def test_build_provider_studio_uses_openai_compatible_lmstudio(monkeypatch) -> None:
    monkeypatch.delenv("LMSTUDIO_API_KEY", raising=False)
    monkeypatch.delenv("LMSTUDIO_BASE_URL", raising=False)

    client = build_provider("studio")

    assert isinstance(client, OpenAIClient)
    assert client.base_url == "http://127.0.0.1:1234/v1"
    assert client.api_key_env == "LMSTUDIO_API_KEY"
    assert client.send_authorization is False
    assert "Authorization" not in client._headers()


def test_load_chat_registry_supports_parameters_alias_and_system_prompt(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "tester"
provider = "studio"
model_id = "gguf/example.gguf"
system_prompt = "You are the test model."
parameters = { temperature = 0.25, top_p = 0.9 }
""".strip()
        + "\n",
        encoding="utf-8",
    )

    registry = load_chat_registry(registry_path)
    model = registry.models["tester"]

    assert model.system_prompt == "You are the test model."
    assert model.options == {"temperature": 0.25, "top_p": 0.9}


def test_load_chat_registry_supports_system_prompt_path(tmp_path: Path) -> None:
    prompt_dir = tmp_path / "prompts"
    prompt_dir.mkdir()
    (prompt_dir / "tester.md").write_text("Loaded from disk.", encoding="utf-8")

    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "tester"
provider = "studio"
model_id = "gguf/example.gguf"
system_prompt_path = "prompts/tester.md"
system_prompt = "Inline tail."
""".strip()
        + "\n",
        encoding="utf-8",
    )

    registry = load_chat_registry(registry_path)
    model = registry.models["tester"]

    assert model.system_prompt == "Loaded from disk.\n\nInline tail."


def test_load_chat_registry_supports_domain_and_mode_profiles(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "oracle"
provider = "studio"
model_id = "gguf/zelda/oracle.gguf"
domain = "adaptive"
mode = "adaptive"

[profile_defaults]
domain = "oos"
mode = "author"

[[domain_profiles]]
name = "oos"
keywords = ["oracle", "hook"]
system_prompt = "oos overlay"

[[mode_profiles]]
name = "author"
keywords = ["patch", "implement"]
system_prompt = "author overlay"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    registry = load_chat_registry(registry_path)

    default_domain = registry.default_domain_profile()
    default_mode = registry.default_mode_profile()

    assert default_domain is not None
    assert default_domain.name == "oos"
    assert default_mode is not None
    assert default_mode.name == "author"
    inferred_domain = registry.infer_domain_profile("please inspect this oracle hook")
    inferred_mode = registry.infer_mode_profile("implement a patch")
    assert inferred_domain is not None and inferred_domain.name == "oos"
    assert inferred_mode is not None and inferred_mode.name == "author"


def test_registry_hides_legacy_oracle_aliases_from_default_model_list(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "oracle"
provider = "studio"
model_id = "gguf/oracle.gguf"
aliases = ["oracle-main-plan"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    chat_registry = load_chat_registry(registry_path)

    public_names = [model.name for model in chat_registry.list_models()]
    all_names = [model.name for model in chat_registry.list_models(include_hidden=True)]
    canonical_oracle = chat_registry.models["oracle"]

    assert "oracle" in public_names
    assert "oracle-main-plan" not in public_names
    assert "oracle-main-plan" not in all_names
    assert "oracle" in all_names
    assert "oracle-main-plan" in canonical_oracle.aliases


def test_resolve_runtime_profiles_use_model_defaults_and_explicit_overrides(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "oracle"
provider = "studio"
model_id = "gguf/oracle.gguf"
domain = "oos"
mode = "author"
thinking_tier = "medium"

[[domain_profiles]]
name = "adaptive"
keywords = ["adaptive"]
system_prompt = "adaptive domain"

[[domain_profiles]]
name = "oos"
keywords = ["oracle"]
system_prompt = "oos domain"

[[domain_profiles]]
name = "alttp-vanilla"
keywords = ["vanilla"]
system_prompt = "alttp domain"

[[mode_profiles]]
name = "author"
keywords = ["implement", "patch", "edit"]
system_prompt = "author mode"

[[mode_profiles]]
name = "trace"
keywords = ["read", "trace", "inspect"]
system_prompt = "trace mode"

[profile_defaults]
domain = "adaptive"
mode = "trace"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    registry = load_chat_registry(registry_path)
    target = registry.models["oracle"]

    domain, mode, effort = registry.resolve_runtime_profiles(
        target,
        "what is this project about?",
        domain_override="",
        mode_override="",
        thinking_tier=None,
    )
    assert domain is not None
    assert domain.name == "oos"
    assert mode is not None
    assert mode.name == "author"
    assert effort == "medium"

    domain, mode, effort = registry.resolve_runtime_profiles(
        target,
        "this seems like vanilla",
        domain_override="alttp-vanilla",
        mode_override="trace",
        thinking_tier="high",
    )
    assert domain is not None
    assert domain.name == "alttp-vanilla"
    assert mode is not None
    assert mode.name == "trace"
    assert effort == "high"

    domain, mode, effort = registry.resolve_runtime_profiles(
        target,
        "read and trace this oracle routine",
        domain_override="",
        mode_override="",
        thinking_tier=None,
    )
    assert domain is not None
    assert domain.name == "oos"
    assert mode is not None
    assert mode.name == "trace"
    assert effort == "medium"


def test_load_chat_registry_supports_visibility_alias_for_domain_and_mode(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "oracle"
provider = "studio"
model_id = "gguf/oracle.gguf"
visibility = "public"
domain = "adaptive"
mode = "adaptive"
aliases = ["oracle-main"]
thinking_tier = "medium"

[[models]]
name = "oracle-main-plan"
provider = "studio"
model_id = "gguf/oracle.gguf"
alias_for = "oracle"
visibility = "hidden"
domain = "adaptive"
mode = "adaptive"
thinking_tier = "high"
""".strip()
        + "\n",
        encoding="utf-8",
    )

    registry = load_chat_registry(registry_path)

    assert [model.name for model in registry.list_models()] == ["oracle"]
    assert {model.name for model in registry.list_models(include_hidden=True)} == {"oracle", "oracle-main-plan"}

    canonical = registry.resolve_model("oracle-main")
    legacy = registry.resolve_model("oracle-main-plan")

    assert canonical.name == "oracle"
    assert canonical.aliases == ["oracle-main"]
    assert canonical.domain == "adaptive"
    assert canonical.mode == "adaptive"
    assert legacy.canonical_name == "oracle"
    assert legacy.visibility == "hidden"
    assert legacy.thinking_tier == "high"


def test_registry_defaults_oracle_profiles_to_adaptive_and_routes_xref_to_oracle(tmp_path: Path) -> None:
    registry_path = tmp_path / "chat_registry.toml"
    registry_path.write_text(
        """
[[models]]
name = "oracle"
provider = "studio"
model_id = "gguf/oracle.gguf"

[profile_defaults]
domain = "adaptive"
mode = "adaptive"

[[domain_profiles]]
name = "adaptive"
keywords = ["cross-reference", "vanilla"]
system_prompt = "adaptive domain"

[[mode_profiles]]
name = "adaptive"
keywords = ["hook", "patch", "trace"]
system_prompt = "adaptive mode"

[[routers]]
name = "oracle"
default_model = "oracle"

[[routers.rules]]
keywords = ["cross-reference", "vanilla"]
model = "oracle"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    chat_registry = load_chat_registry(registry_path)

    default_domain = chat_registry.default_domain_profile()
    default_mode = chat_registry.default_mode_profile()

    assert default_domain is not None
    assert default_domain.name == "adaptive"
    assert default_mode is not None
    assert default_mode.name == "adaptive"

    oracle_router = chat_registry.resolve_router("oracle")
    assert oracle_router is not None
    assert oracle_router.default_model == "oracle"
    assert chat_registry.route_prompt(oracle_router, "cross-reference this vanilla ALTTP hook point") == ["oracle"]


def test_oracle_router_response_label_hides_internal_target_name() -> None:
    router = ChatRouter(name="oracle")
    target = ChatModel(name="nayru", provider="studio", model_id="gguf/example.gguf")

    assert _response_label(router, target) == "oracle"
    assert _response_label(ChatRouter(name="avatar"), target) == "nayru"
    assert _response_label(None, target) == ""


def test_oracle_teacher_router_defaults_to_v5_and_escalates_weak_families() -> None:
    registry = load_chat_registry()

    v5 = registry.resolve_model("oracle-9b-v5")
    assert v5.model_id == "gguf/zelda/oracle-9b-candidate-v5-nothink-q4km.gguf"
    assert registry.resolve_model("oracle-9b-candidate-v5").name == "oracle-9b-v5"

    teacher = registry.resolve_model("oracle-14b-teacher")
    assert teacher.model_id == "gguf/zelda/qwen3-oracle-14b-v8-q4km.gguf"
    assert registry.resolve_model("qwen3-oracle-14b-v8").name == "oracle-14b-teacher"

    router = registry.resolve_router("oracle-teacher")
    assert router is not None
    assert router.default_model == "oracle-9b-v5"

    teacher_prompts = [
        "Why does the songbank swap cause a music blackout after the boss?",
        "The hook stub overwrote the original logic - what displaced instruction is missing?",
        "Explain the jsr/rtl return contract for this bank $02 routine.",
        "This asar patch fails to assemble, fix the compile error.",
    ]
    for prompt in teacher_prompts:
        assert registry.route_prompt(router, prompt) == ["oracle-14b-teacher"], prompt

    default_prompts = [
        "Walk me through how the overworld overlay animation loads.",
        "Where does OOS store the mask form state in SRAM?",
    ]
    for prompt in default_prompts:
        assert registry.route_prompt(router, prompt) == ["oracle-9b-v5"], prompt

    # Provenance: teacher-routed responses must be labeled with the answering
    # model, so the router name must not use the label-hiding "oracle" name.
    assert _response_label(router, teacher) == "oracle-14b-teacher"
    assert _response_label(router, v5) == "oracle-9b-v5"


def test_oracle_teacher_shadows_default_only_on_escalation() -> None:
    registry = load_chat_registry()
    router = registry.resolve_router("oracle-teacher")
    assert router is not None and router.shadow_default
    assert registry.shadow_model(router, ["oracle-14b-teacher"]) == "oracle-9b-v5"
    assert registry.shadow_model(router, ["oracle-9b-v5"]) is None
    keyword, rule = registry.match_rule(router, "The asar patch fails to assemble") or ("", None)
    assert rule is not None and rule.model == "oracle-14b-teacher" and keyword
    assert registry.shadow_model(ChatRouter(name="x", default_model="a"), ["b"]) is None


def test_run_chat_logs_escalated_turn_with_shadow_answer(monkeypatch, tmp_path: Path) -> None:
    import json
    from types import SimpleNamespace

    from afs_scawful import chat_harness

    calls: list[tuple[str, list[dict[str, str]]]] = []

    class FakeProvider:
        async def chat(self, *, model, messages, **_):
            calls.append((model, [dict(m) for m in messages]))
            return SimpleNamespace(text=f"answer from {model}", error=None)

    inputs = iter(["The asar patch fails to assemble, fix it.", "/bad teacher missed the rep", "Where is the mask state?", "/exit"])
    monkeypatch.setattr(chat_harness, "build_provider", lambda *a, **k: FakeProvider())
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))
    monkeypatch.setenv("ROUTER_DISAGREEMENT_LOG_DIR", str(tmp_path / "rd"))
    monkeypatch.setenv("FEEDBACK_LOG_DIR", str(tmp_path / "fb"))

    assert chat_harness.run_chat(model=None, router="oracle-teacher", provider=None, system=None, system_path=None,
                                 temperature=0.0, top_p=1.0, max_tokens=64, thinking_tier=None) == 0

    teacher_id = "gguf/zelda/qwen3-oracle-14b-v8-q4km.gguf"
    v5_id = "gguf/zelda/oracle-9b-candidate-v5-nothink-q4km.gguf"
    # Escalated turn: teacher answers, v5 shadows on the same messages; the plain turn has no shadow.
    assert [model for model, _ in calls] == [teacher_id, v5_id, v5_id]
    assert calls[1][1] == calls[0][1]

    (log,) = (tmp_path / "rd").glob("disagreements_*.jsonl")
    (record,) = [json.loads(line) for line in log.read_text().splitlines()]
    assert record["router"] == "oracle-teacher" and record["matched_keyword"]
    assert record["routed"] == {"model": "oracle-14b-teacher", "model_id": teacher_id, "response": f"answer from {teacher_id}"}
    assert record["shadow"]["model"] == "oracle-9b-v5" and record["shadow"]["response"] == f"answer from {v5_id}"
    assert record["messages"][-1]["content"].startswith("The asar patch")

    (fb_log,) = (tmp_path / "fb").glob("feedback_*.jsonl")
    (feedback,) = [json.loads(line) for line in fb_log.read_text().splitlines()]
    assert feedback["feedback_score"] == -1 and feedback["metadata"]["disagreement_id"] == record["id"]
