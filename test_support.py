"""Provide local test profiles without creating production settings."""
from unittest.mock import patch
import mediator as m


def install_profiles(case, root):
    directory = root / "materials"
    directory.mkdir()
    for name, port in m.PORTS.items():
        provider = dict(name=name, env=["OPENCODE_TEST_KEY"], package="fake",
                        settings=dict(baseURL=f"http://127.0.0.1:{port}/"),
                        models={"fake": {}})
        config = dict(model=name + "/fake", providers={name: provider})
        (directory / f"opencode-{name}.jsonc").write_text(m.dump(config))
    override = patch.object(m, "ROOT", root)
    override.start()
    case.addCleanup(override.stop)
