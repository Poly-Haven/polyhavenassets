"""The banner at the top of the Bulk Download dialog: what happened to the remembered job, and Start Over."""

from .. import ephemeral


def draw_banner(layout):
    banner = ephemeral.bulk_banner
    if not banner:
        return
    split = layout.split(factor=0.82)
    split.label(text=banner["text"], icon="ERROR" if banner["kind"] == "interrupted" else "RECOVER_LAST")
    split.operator("pha.bulk_download_reset", text="Start Over", icon="LOOP_BACK")
