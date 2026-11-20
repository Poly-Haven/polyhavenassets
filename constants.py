import bpy
import os
import requests
import sys

# Base URL for api.polyhaven.com. Overridable so the news feature can be tested
# against a local api before release (other legacy endpoints remain hardcoded).
API_URL = "https://api.polyhaven.com"
DATA_DIR = os.path.join(
    os.path.abspath(os.path.join(bpy.utils.resource_path("USER"), "..")),
    "data",
    "polyhaven",
)
REQ_HEADERS = requests.utils.default_headers()
_version = ".".join(str(v) for v in sys.modules[__package__].bl_info["version"])
# admin's download stats classify add-on traffic on the "Blender: PH Assets" prefix, and build_release.py
# inserts the platform after it (" - Patreon"), so keep that exact text first.
REQ_HEADERS.update({"User-Agent": "Blender: PH Assets" + f"/{_version} (Blender {bpy.app.version_string})"})
