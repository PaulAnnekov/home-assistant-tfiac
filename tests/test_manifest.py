"""Test repository and manifest invariants."""

import json
from pathlib import Path


def _translation_leaf_paths(
    value: object, path: tuple[str, ...] = ()
) -> set[tuple[str, ...]]:
    """Return every leaf path in one Home Assistant translation document."""
    if not isinstance(value, dict):
        return {path}
    return {
        leaf_path
        for key, nested_value in value.items()
        for leaf_path in _translation_leaf_paths(nested_value, (*path, str(key)))
    }


def test_manifest_is_dependency_free() -> None:
    """The integration must never recreate the legacy dependency chain."""
    manifest = json.loads(
        Path("custom_components/tfiac/manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["domain"] == "tfiac"
    assert manifest["config_flow"] is True
    assert manifest["dependencies"] == ["network"]
    assert manifest["integration_type"] == "hub"
    assert manifest["iot_class"] == "local_polling"
    assert manifest["single_config_entry"] is True
    assert manifest["version"] == "0.1.1"
    assert "requirements" not in manifest


def test_ukrainian_translation_matches_english_keys() -> None:
    """Ukrainian UI strings cover the same Home Assistant surface as English."""
    translations = Path("custom_components/tfiac/translations")
    english = json.loads((translations / "en.json").read_text(encoding="utf-8"))
    ukrainian = json.loads((translations / "uk.json").read_text(encoding="utf-8"))

    assert _translation_leaf_paths(ukrainian) == _translation_leaf_paths(english)
    assert "{devices}" in ukrainian["config"]["step"]["confirm"]["description"]
    assert "{device}" in ukrainian["exceptions"]["command_failed"]["message"]
    assert ukrainian["entity"]["switch"]["health"]["name"] == "Іонізатор"
