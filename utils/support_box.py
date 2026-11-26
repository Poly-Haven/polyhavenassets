import os
import logging
from ..constants import DATA_DIR

log = logging.getLogger(__name__)

# The "Already a patron? Hide this" choice of the asset browser sidebar. A marker file in the cross-version DATA_DIR,
# like the dismissed news: it survives Blender upgrades and the in-Blender updater (which only replaces .py files).
# Delete the file to bring the message back.
HIDDEN_FILE = os.path.join(DATA_DIR, "support_box_hidden")
_hidden = None  # read from disk once per session


def is_hidden():
    global _hidden
    if _hidden is None:
        _hidden = os.path.isfile(HIDDEN_FILE)
    return _hidden


def hide():
    global _hidden
    _hidden = True
    try:
        os.makedirs(os.path.dirname(HIDDEN_FILE), exist_ok=True)
        with open(HIDDEN_FILE, "w") as f:
            f.write("1\n")
    except OSError as e:
        log.warning(f"Could not record that the support message is hidden: {e}")
