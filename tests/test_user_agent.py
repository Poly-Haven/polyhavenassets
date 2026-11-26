"""constants.py: the User-Agent's platform comes from early_access.json when the zip's patched constants.py is gone (the updater)."""

import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402

BASE = "Blender: PH Assets"
TMP = fixtures.WORK / "ua_marker" / "user_agent"  # never the repo's own early_access.json


def ua(content=None, name=BASE):
    """The name constants.py builds for an early_access.json holding `content` (bytes or str; None = no file)."""
    constants = fixtures.addon_module("constants")
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    path = TMP / "early_access.json"
    if content is not None:
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return constants._ua_with_channel(name, str(path))


def test_runtime_channel():
    fixtures.load_addon()
    check(ua() == BASE, "no early_access.json: unchanged", ua())
    check(ua('{"early_access": true}') == BASE + " - Early Access", "file without a channel: Early Access", ua('{"early_access": true}'))
    for channel in ("Blender Market", "Patreon"):
        got = ua('{"early_access": true, "channel": "%s"}' % channel)
        check(got == f"{BASE} - {channel}", f"known channel {channel}", got)
    for name, content in (
        ("unknown channel", '{"early_access": true, "channel": "GitHub"}'),
        ("channel with a header injection", '{"channel": "Patreon\r\nX-Evil: 1"}'),
        ("channel that is not a string", '{"channel": ["Patreon"]}'),
        ("unhashable channel", '{"channel": {"a": 1}}'),
        ("malformed JSON", '{"early_access": tru'),
        ("empty file", ""),
        ("JSON list", '["Patreon"]'),
        ("JSON string", '"Patreon"'),
        ("JSON null", "null"),
        ("not UTF-8", b"\xff\xfe\x00{"),
    ):
        got = ua(content)
        check(got == BASE + " - Early Access", f"{name}: Early Access", got)


def test_baked_suffix_wins():
    fixtures.load_addon()
    for baked in (BASE + " - Patreon", BASE + " - Blender Market"):
        for content in ('{"early_access": true}', '{"channel": "Blender Market"}', '{"channel": "Patreon"}', "not json"):
            got = ua(content, baked)
            check(got == baked, f"baked {baked[len(BASE):]} with {content[:24]!r}: unchanged", got)


def test_unreadable_path():
    fixtures.load_addon()
    constants = fixtures.addon_module("constants")
    shutil.rmtree(TMP, ignore_errors=True)
    (TMP / "early_access.json").mkdir(parents=True)  # a folder where the file should be
    check(constants._ua_with_channel(BASE, str(TMP / "early_access.json")) == BASE, "a folder instead of the file: unchanged")
    shutil.rmtree(TMP, ignore_errors=True)


def test_live_header():
    """The header constants.py built at import is the name plus /version (Blender x), starting with the prefix admin matches."""
    fixtures.load_addon()
    constants = fixtures.addon_module("constants")
    header = constants.REQ_HEADERS["User-Agent"]
    check(header.startswith(BASE), "header starts with the prefix", header)
    check(header.endswith(f"/{constants._version} (Blender {bpy.app.version_string})"), "header ends with version and Blender", header)
    check(os.path.dirname(os.path.abspath(constants.__file__)) == str(fixtures.REPO), "constants.py is the repo's own")
    print("HEADER", header)


if __name__ == "__main__":
    fixtures.run(test_runtime_channel, test_baked_suffix_wins, test_unreadable_path, test_live_header)
