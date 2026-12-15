from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ...domain.entities.identity_refs import BidRef
from ...domain.entities.page import Page
from ..dtos.render_result_dto import RenderResult


@dataclass(frozen=True)
class RenderFrame:
    x_pts: float
    y_pts: float
    w_pts: float
    h_pts: float


@dataclass(frozen=True)
class PageEffectSwitches:
    apply_invert_effect: bool = True
    apply_bitonal_effect: bool = True


DEFAULT_PAGE_EFFECT_SWITCHES = PageEffectSwitches()


class IPageRenderingService(Protocol):
    def render_page_async(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        rotation: int,
        callback: Callable[[RenderResult], None],
        priority: int = 0,
        *,
        invert: bool = False,
        bitonal: bool = False,
        tint_rgb: tuple[int, int, int] | None = None,
        effect_switches: PageEffectSwitches = DEFAULT_PAGE_EFFECT_SWITCHES,
    ) -> str: ...
    def render_composite_async(
        self,
        page: Page,
        bid_ref: BidRef | None,
        render_scale: float,
        rotation: int,
        callback: Callable[[RenderResult], None],
        priority: int = 0,
    ) -> str: ...
    def render_overlay_async(
        self,
        page: Page,
        show_mode: int,
        rotation: int,
        render_scale: float,
        callback: Callable[[RenderResult], None],
        priority: int = 0,
        apply_invert_effect: bool = True,
        apply_bitonal_effect: bool = True,
    ) -> str: ...
    def render_frame_async(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        rotation: int,
        frame: RenderFrame,
        callback: Callable[[RenderResult], None],
        priority: int = 1,
        *,
        invert: bool = False,
        bitonal: bool = False,
        tint_rgb: tuple[int, int, int] | None = None,
    ) -> str: ...
    def render_composite_frame_async(
        self,
        page: Page,
        bid_ref: BidRef | None,
        scale: float,
        rotation: int,
        frame: RenderFrame,
        callback: Callable[[RenderResult], None],
        priority: int = 1,
    ) -> str: ...
    def extract_pdf_text_async(
        self,
        file_path: str,
        page_index: int,
        callback: Callable[[RenderResult], None],
        priority: int = 2,
    ) -> str: ...
    def run_job_async(
        self,
        job: Callable[[], object],
        callback: Callable[[RenderResult], None],
        priority: int = 2,
    ) -> str: ...
    def cancel_request(self, request_id: str) -> None: ...
    def shutdown(self) -> None: ...
