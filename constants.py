import bpy
import json
import os
import requests
import sys

# Base URL for api.polyhaven.com. Overridable so the news feature can be tested
# against a local api before release (other legacy endpoints remain hardcoded).
API_URL = "https://api.polyhaven.com"
PATREON_URL = "https://www.patreon.com/polyhaven/overview"


def patreon_url(surface):
    """The Patreon page, tagged with the part of the add-on the click came from."""
    return f"{PATREON_URL}?utm_source=blender-addon&utm_content={surface}"


DATA_DIR = os.path.join(
    os.path.abspath(os.path.join(bpy.utils.resource_path("USER"), "..")),
    "data",
    "polyhaven",
)
REQ_HEADERS = requests.utils.default_headers()
REQ_TIMEOUT = (10, 30)  # (connect, read) seconds for every request that has none of its own; read is per socket read
_version = ".".join(str(v) for v in sys.modules[__package__].bl_info["version"])
# admin's download stats classify add-on traffic on the "Blender: PH Assets" prefix, and build_release.py
# inserts the platform after it (" - Patreon"), so keep that exact text first. When the updater has replaced that
# patched file, the platform comes from the channel in early_access.json instead, or " - Early Access" without one.
_UA_NAME = "Blender: PH Assets"
_UA_CHANNELS = ("Blender Market", "Patreon")  # the only values that may reach a header; same as build_release.py


def _ua_with_channel(name, path):
    """name unchanged if build_release.py baked a platform into it or there is no early_access.json at `path`;
    otherwise name plus the file's channel when it is a known one, else " - Early Access". Never raises."""
    if " - " in name or not os.path.isfile(path):
        return name
    channel = None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("channel") in _UA_CHANNELS:
            channel = data["channel"]
    except Exception:
        pass
    return f"{name} - {channel or 'Early Access'}"


_ua_name = _ua_with_channel(_UA_NAME, os.path.join(os.path.dirname(os.path.abspath(__file__)), "early_access.json"))
REQ_HEADERS.update({"User-Agent": _ua_name + f"/{_version} (Blender {bpy.app.version_string})"})
