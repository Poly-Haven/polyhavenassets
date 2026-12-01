# Data meant only for temporary use.

recently_downloaded = []

# News/announcements: the item selected for this session (or None), and a guard so
# we only pick one per session (see hand_check_news in __init__.py).
news_item = None
news_checked = False

# The funding milestone ring of the asset browser sidebar, set when a fetch finishes: {"icon_id": int, "lines": (goal,
# count, what is left)}, or None to draw nothing.
milestone_ring = None  # plus "link": the goal's page, or None; see draw_milestone_ring

# How many assets are in early access now (numEaAssets of the same response, set by the same fetch, ring or no ring),
# or None when it is not known: the support box says "more" then.
ea_assets = None

# The Bulk Download dialog's banner for a remembered job: {"kind": "interrupted" | "completed", "text": str}, or None.
bulk_banner = None
