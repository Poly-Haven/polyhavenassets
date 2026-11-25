"""Run by test_hdri_controls.py in a separate `blender -b --factory-startup <file.blend>`, so the add-on is not
loaded: renders the file's world and writes the pixels as JSON. Args after "--": engine, output exr, output json."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import hdri_render  # noqa: E402

engine, out_exr, out_json = sys.argv[sys.argv.index("--") + 1 :]
loaded = any(name.startswith("polyhavenassets") for name in sys.modules)
pixels = hdri_render.render(engine, out_exr)
Path(out_json).write_text(json.dumps({"addon_loaded": loaded, "pixels": pixels}))
