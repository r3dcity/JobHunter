"""4-Layer Hybrid Universal UI Application Engine (Navigator, Multi-Frame DOM Graph, Widget Primitives, Vision SoM)."""

from jobhunter.apply.universal_ui.dom_graph import (
    MultiFrameSnapshot,
    extract_multiframe_snapshot,
    resolve_frame_locator,
)
from jobhunter.apply.universal_ui.page_navigator import (
    dismiss_overlays_and_cookies,
    navigate_to_application_form,
)
from jobhunter.apply.universal_ui.vision_som import (
    VisionActionPlan,
    VisionMarkAction,
    execute_vision_som_step,
)
from jobhunter.apply.universal_ui.widget_primitives import (
    fill_contenteditable,
    fill_custom_dropdown,
    split_phone_number,
    upload_file_universal,
    wait_for_dom_settled,
)

__all__ = [
    "MultiFrameSnapshot",
    "VisionActionPlan",
    "VisionMarkAction",
    "dismiss_overlays_and_cookies",
    "execute_vision_som_step",
    "extract_multiframe_snapshot",
    "fill_contenteditable",
    "fill_custom_dropdown",
    "navigate_to_application_form",
    "resolve_frame_locator",
    "split_phone_number",
    "upload_file_universal",
    "wait_for_dom_settled",
]
