#include <nanobind/nanobind.h>
#include <nanobind/stl/vector.h>
#include <nanobind/stl/tuple.h>
#include <nanobind/stl/pair.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/optional.h>
#include <nanobind/ndarray.h>
#include "pdf/pdf_renderer.hpp"
#include <cstddef>
#include <cstdint>
namespace nb = nanobind;
using namespace ost_pdf;
NB_MODULE(ost_pdf, m)
{
        m.doc() = "High-performance PDF rendering for OST Visualizer using PDFium";
        nb::class_<PageInfo>(m, "PageInfo",
                             "Resolved PDF page metadata. All dimensions in PDF points "
                             "(1/72 inch). intrinsic_rotation is the page's /Rotate entry "
                             "in degrees (0/90/180/270). effective_* match PDFium's "
                             "loaded page width/height, which are already rotation-aware.")
            .def_ro("media_width_pts", &PageInfo::media_width_pts,
                    "Displayed page width in points: the MediaBox clipped by the CropBox, "
                    "after /Rotate; the same value as effective_width_pts")
            .def_ro("media_height_pts", &PageInfo::media_height_pts,
                    "Displayed page height in points: the MediaBox clipped by the CropBox, "
                    "after /Rotate; the same value as effective_height_pts")
            .def_ro("crop_width_pts", &PageInfo::crop_width_pts,
                    "Crop/bounding-box width in points, or 0 if unavailable")
            .def_ro("crop_height_pts", &PageInfo::crop_height_pts,
                    "Crop/bounding-box height in points, or 0 if unavailable")
            .def_ro("effective_width_pts", &PageInfo::effective_width_pts,
                    "Loaded page width in points after PDFium applies page rotation")
            .def_ro("effective_height_pts", &PageInfo::effective_height_pts,
                    "Loaded page height in points after PDFium applies page rotation")
            .def_ro("intrinsic_rotation", &PageInfo::intrinsic_rotation,
                    "Page /Rotate value in degrees: 0, 90, 180, or 270")
            .def_ro("page_label", &PageInfo::page_label,
                    "Page label string from the document, or empty");
        nb::class_<PDFTextChar>(m, "PDFTextChar",
                                "One embedded PDF text character with a raw PDF user-space box")
            .def_ro("text", &PDFTextChar::text,
                    "Character text as UTF-8")
            .def_ro("left", &PDFTextChar::left,
                    "Left coordinate in PDF user-space points")
            .def_ro("right", &PDFTextChar::right,
                    "Right coordinate in PDF user-space points")
            .def_ro("bottom", &PDFTextChar::bottom,
                    "Bottom coordinate in PDF user-space points")
            .def_ro("top", &PDFTextChar::top,
                    "Top coordinate in PDF user-space points")
            .def_ro("page_index", &PDFTextChar::page_index,
                    "Zero-based page index");
        nb::class_<PDFTextRun>(m, "PDFTextRun",
                               "A contiguous PDF text run with raw PDF user-space boxes")
            .def_ro("text", &PDFTextRun::text,
                    "Text content as UTF-8")
            .def_ro("left", &PDFTextRun::left,
                    "Left coordinate in PDF user-space points")
            .def_ro("right", &PDFTextRun::right,
                    "Right coordinate in PDF user-space points")
            .def_ro("bottom", &PDFTextRun::bottom,
                    "Bottom coordinate in PDF user-space points")
            .def_ro("top", &PDFTextRun::top,
                    "Top coordinate in PDF user-space points")
            .def_ro("page_index", &PDFTextRun::page_index,
                    "Zero-based page index")
            .def_ro("chars", &PDFTextRun::chars,
                    "Character boxes in reading order");
        nb::class_<PDFPathItem>(m, "PDFPathItem",
                                "One straight piece of a PDF path with its paint attributes. "
                                "Coordinates are PDF user-space points; widths and dashes are "
                                "scaled by the object's transform.")
            .def_ro("x1", &PDFPathItem::x1, "Start x in PDF user-space points")
            .def_ro("y1", &PDFPathItem::y1, "Start y in PDF user-space points")
            .def_ro("x2", &PDFPathItem::x2, "End x in PDF user-space points")
            .def_ro("y2", &PDFPathItem::y2, "End y in PDF user-space points")
            .def_ro("stroke_width", &PDFPathItem::stroke_width,
                    "Stroke width in points after the object transform; 0 is a hairline")
            .def_ro("dash", &PDFPathItem::dash,
                    "Dash array in points after the object transform; empty when solid")
            .def_ro("stroke_rgba", &PDFPathItem::stroke_rgba,
                    "Stroke color packed as 0xRRGGBBAA")
            .def_ro("fill_rgba", &PDFPathItem::fill_rgba,
                    "Fill color packed as 0xRRGGBBAA")
            .def_ro("stroked", &PDFPathItem::stroked, "True when the path is stroked")
            .def_ro("filled", &PDFPathItem::filled, "True when the path is filled")
            .def_ro("curve", &PDFPathItem::curve,
                    "True when the piece comes from a flattened Bezier curve")
            .def_ro("closed", &PDFPathItem::closed,
                    "True when the piece belongs to a closed subpath")
            .def_ro("object_id", &PDFPathItem::object_id,
                    "Page object index path; Form XObject children add .index")
            .def_ro("subpath_index", &PDFPathItem::subpath_index,
                    "Zero-based subpath index inside the object")
            .def_ro("segment_index", &PDFPathItem::segment_index,
                    "Zero-based piece index inside the object");
        nb::class_<PDFPathExtraction>(m, "PDFPathExtraction",
                                      "Path pieces of one page and whether the cap was reached")
            .def_ro("items", &PDFPathExtraction::items, "Path pieces in content order")
            .def_ro("truncated", &PDFPathExtraction::truncated,
                    "True when more pieces exist than max_items");
        nb::class_<RenderedPage>(m, "RenderedPage",
                                 "A rendered PDF page as BGRA pixel data")
            .def_ro("width", &RenderedPage::width,
                    "Width in pixels")
            .def_ro("height", &RenderedPage::height,
                    "Height in pixels")
            .def_ro("stride", &RenderedPage::stride,
                    "Bytes per row (width * 4 for BGRA)")
            .def("to_bytes", [](const RenderedPage &page)
                 { return nb::bytes(
                       reinterpret_cast<const char *>(page.pixels.data()),
                       page.pixels.size()); }, "Get pixel data as bytes (BGRA format)")
            .def("to_memoryview", [](const RenderedPage &page)
                 {
                size_t shape[3] = {static_cast<size_t>(page.height), static_cast<size_t>(page.width), 4};
                int64_t strides[3] = {static_cast<int64_t>(page.stride), 4, 1};
                return nb::ndarray<nb::numpy, uint8_t>(
                    const_cast<uint8_t *>(page.pixels.data()), 3, shape, nb::handle(), strides); }, "Get pixel data as memoryview (BGRA format, shape: height x width x 4)");
        nb::class_<RenderCancelToken>(m, "RenderCancelToken",
                                      "Cooperative cancellation token for PDFium progressive renders")
            .def(nb::init<>(),
                 "Create a render cancellation token")
            .def("cancel", &RenderCancelToken::cancel,
                 "Request cancellation of an active progressive render")
            .def("reset", &RenderCancelToken::reset,
                 "Clear the cancellation request")
            .def("is_cancelled", &RenderCancelToken::is_cancelled,
                 "Return True when cancellation has been requested");
        nb::class_<PDFRenderer>(m, "PDFRenderer",
                                "High-performance PDF renderer using PDFium")
            .def(nb::init<>(),
                 "Create a new PDF renderer instance")
            .def("open", &PDFRenderer::open,
                 nb::arg("path"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Open a PDF file. Returns True on success.")
            .def("close", &PDFRenderer::close,
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Close the currently open PDF")
            .def("is_open", &PDFRenderer::is_open,
                 "Check if a PDF is currently open")
            .def("get_last_error", &PDFRenderer::get_last_error,
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Say why the last call failed, without the file path; empty after a success")
            .def("page_count", &PDFRenderer::page_count,
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Get the number of pages in the PDF")
            .def("page_loads", &PDFRenderer::page_loads,
                 "Number of pages PDFium has loaded and parsed for this renderer")
            .def("page_size", &PDFRenderer::page_size,
                 nb::arg("page_index"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Get page size in points (1/72 inch). Returns (width, height) tuple.")
            .def("page_label", &PDFRenderer::page_label,
                 nb::arg("page_index"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 "Get the page label for a page. Returns empty string if no label.")
            .def("page_info", &PDFRenderer::page_info,
                 nb::arg("page_index"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Resolve all PDF metadata for a single page in one call.
Returns a PageInfo with media_*_pts (the displayed page size: cropped
and rotated, not the raw MediaBox), crop_*_pts (page bounding/crop
box, unrotated), effective_*_pts (PDFium loaded page dimensions,
already rotation-aware), intrinsic_rotation in degrees, and
page_label. Returns None if the page index is invalid.
)doc")
            .def("all_page_info", &PDFRenderer::all_page_info,
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Return PageInfo for every page in the document, in order. Loads each
page once to read intrinsic rotation. Use this in preference to calling
page_info() in a Python loop.
)doc")
            .def("extract_path_segments", &PDFRenderer::extract_path_segments,
                 nb::arg("page_index"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Extract straight PDF path segments from a page.
Coordinates are PDF user-space points with the origin at the bottom-left
of the loaded page. Curves, text outlines, and image content are ignored.
)doc")
            .def("extract_path_items", &PDFRenderer::extract_path_items,
                 nb::arg("page_index"),
                 nb::arg("max_items"),
                 nb::arg("box") = nb::none(),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Extract PDF path pieces with stroke width, dash array, colors, paint mode
and stable object ids. Bezier curves are flattened into short straight
pieces marked curve, and Form XObjects are followed with their transforms.
Coordinates are PDF user-space points with the origin at the bottom-left
of the loaded page. With box (left, bottom, right, top in the same
space) only pieces touching the box are returned and counted, so
max_items applies after the box. Stops after max_items pieces and sets
truncated.
)doc")
            .def("extract_text_runs", &PDFRenderer::extract_text_runs,
                 nb::arg("page_index"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Extract embedded PDF text as word-like runs with character boxes.
Coordinates are PDF user-space points with the origin at the bottom-left
of the loaded page. This does not perform OCR and returns an empty list
when the page has no embedded text.
)doc")
            .def("render_page_frame", &PDFRenderer::render_page_frame,
                 nb::arg("page_index"),
                 nb::arg("scale"),
                 nb::arg("frame_x_pts"),
                 nb::arg("frame_y_pts"),
                 nb::arg("frame_w_pts"),
                 nb::arg("frame_h_pts"),
                 nb::arg("rotation") = 0,
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Render a PDF page frame to BGRA pixels.
Args:
    page_index: Zero-based page index
    scale: Render scale (1.0 = 72 DPI)
    frame_x_pts: Left of the frame in top-left page-canvas points
    frame_y_pts: Top of the frame in top-left page-canvas points
    frame_w_pts: Frame width in points
    frame_h_pts: Frame height in points
    rotation: user-applied rotation in degrees
Returns:
    RenderedPage clipped to the loaded page bounds, or None on failure
)doc")
            .def("render_page_frame_cancellable", &PDFRenderer::render_page_frame_cancellable,
                 nb::arg("page_index"),
                 nb::arg("scale"),
                 nb::arg("frame_x_pts"),
                 nb::arg("frame_y_pts"),
                 nb::arg("frame_w_pts"),
                 nb::arg("frame_h_pts"),
                 nb::arg("rotation"),
                 nb::arg("cancel_token"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Render a PDF page frame using PDFium progressive rendering.
Returns None when cancellation is requested or rendering fails.
)doc")
            .def("render_page", &PDFRenderer::render_page,
                 nb::arg("page_index"),
                 nb::arg("scale") = 1.0f,
                 nb::arg("rotation") = 0,
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Render a PDF page to BGRA pixels.
Args:
    page_index: Zero-based page index
    scale: Render scale (1.0 = 72 DPI, 2.0 = 144 DPI, etc.)
    rotation: user-applied rotation in DEGREES (0/90/180/270).
              Out-of-range values are normalized to the nearest
              multiple of 90. PDF intrinsic rotation is already
              applied by FPDF_LoadPage; this is additive on top.
Returns:
    RenderedPage object or None if rendering failed
Example:
    renderer = ost_pdf.PDFRenderer()
    if renderer.open("document.pdf"):
        page = renderer.render_page(0, scale=2.0)  # 144 DPI
        if page:
            # Use page.to_bytes() for QImage construction
            data = page.to_bytes()
            # Or page.to_memoryview() for numpy array
)doc")
            .def("render_page_cancellable", &PDFRenderer::render_page_cancellable,
                 nb::arg("page_index"),
                 nb::arg("scale"),
                 nb::arg("rotation"),
                 nb::arg("cancel_token"),
                 nb::call_guard<nb::gil_scoped_release>(),
                 R"doc(
Render a PDF page using PDFium progressive rendering.
Returns None when cancellation is requested or rendering fails.
)doc");
        m.def("initialize", &initialize_pdfium,
              "Initialize PDFium library (called automatically on first use)");
        m.def("shutdown", &shutdown_pdfium,
              "Shutdown PDFium library (called automatically at program exit)");
        m.def("pdfium_entry_counts", &pdfium_entry_counts,
              "Return (entries, unlocked_entries): PDFium entries made by this module "
              "and how many ran without the module's process-wide PDFium lock. "
              "unlocked_entries stays 0 in a correct build.");
        m.attr("__version__") = "1.0.0";
}
