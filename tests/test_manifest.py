"""Test repository and manifest invariants."""

import json
from pathlib import Path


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
    assert manifest["version"] == "0.1.0"
    assert "requirements" not in manifest
