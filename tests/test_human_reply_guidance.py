import json
import re
from pathlib import Path

import pytest

from meta_research.bundle_skill import _bundle_skill_resources
from meta_research.idea_skill import _idea_skill_resources
from meta_research.owners.common import canonical_hash
from meta_research.root_capabilities import ROOT_AGENT_KINDS, root_capability_profile


@pytest.mark.parametrize("loader", [_idea_skill_resources, _bundle_skill_resources])
def test_actual_packaged_stage_guidance_selects_reply_readers_and_optional_intake(tmp_path, loader):
    from test_public_guidance_delivery import _developer
    from test_root_capability_floor import _invoke_root_without_tool_activity

    resources = loader()
    root_kind = "idea" if loader is _idea_skill_resources else "bundle"
    _, argv = _invoke_root_without_tool_activity(tmp_path, root_kind=root_kind)
    developer = _developer(argv)
    source = Path(developer.split("Role skill source: ", 1)[1].splitlines()[0])
    skill = source.read_text(encoding="utf-8")
    assert skill == resources["SKILL.md"] and skill.strip() in developer
    linked_resources = {target.partition("#")[0] for target in re.findall(r"\]\(([^)]+)\)", skill)}
    assert "../references/materials-and-custody.md" in linked_resources
    actual = (source.parent / "../references/materials-and-custody.md").read_text(encoding="utf-8")
    assert actual == resources["references/materials-and-custody.md"]
    assert actual not in developer
    assert "effects.reconcile" in actual
    assert "human_interaction.read" in actual
    assert "Human Interact" in actual or "human_request.open" in actual
