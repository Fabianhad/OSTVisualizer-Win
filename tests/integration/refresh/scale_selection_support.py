import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.presentation.components.page_combo import PageComboBox


class _RefreshSidebar:
    bid_layers_sidebar = None
    conditions_sidebar = None

    def __init__(self, page_combo: PageComboBox, refreshed_bid: Bid) -> None:
        self._page_combo = page_combo
        self._refreshed_bid = refreshed_bid
        self.clear_calls = 0

    def clear_sidebars(self) -> None:
        self.clear_calls += 1
        self._page_combo.clear()

    def load_bid_layers_sidebar(self) -> None:
        pass

    def load_conditions_sidebar(self) -> None:
        pass

    def update_conditions_quantities(self) -> None:
        pass
