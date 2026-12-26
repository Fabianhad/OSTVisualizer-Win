#include "pdf_renderer.hpp"
#include <fpdfview.h>
#include <fpdf_doc.h>
#include <fpdf_edit.h>
#include <fpdf_progressive.h>
#include <fpdf_text.h>
#include <algorithm>
#include <cmath>
#include <atomic>
#include <limits>
#include <mutex>
#include <new>
#include <stdexcept>
#include <cstddef>
#include <thread>
#include <utility>
namespace ost_pdf
{
#define DOC() (static_cast<FPDF_DOCUMENT>(doc_))
    constexpr std::size_t kLoadedPageCapacity = 2;
    static std::atomic<bool> g_initialized{false};
    namespace
    {
        class PdfiumLock
        {
        public:
            void lock()
            {
                mutex_.lock();
                if (depth_++ == 0)
                {
                    owner_.store(std::this_thread::get_id());
                }
            }
            bool try_lock()
            {
                if (!mutex_.try_lock())
                {
                    return false;
                }
                if (depth_++ == 0)
                {
                    owner_.store(std::this_thread::get_id());
                }
                return true;
            }
            void unlock()
            {
                if (--depth_ == 0)
                {
                    owner_.store(std::thread::id());
                }
                mutex_.unlock();
            }
            bool held_by_current_thread() const
            {
                return owner_.load() == std::this_thread::get_id();
            }

        private:
            std::recursive_mutex mutex_;
            std::atomic<std::thread::id> owner_{};
            int depth_ = 0;
        };
        PdfiumLock &pdfium_lock()
        {
            static PdfiumLock *lock = new PdfiumLock();
            return *lock;
        }
        std::atomic<std::uint64_t> g_pdfium_entries{0};
        std::atomic<std::uint64_t> g_unlocked_pdfium_entries{0};
        void note_pdfium_entry()
        {
            g_pdfium_entries.fetch_add(1);
            if (!pdfium_lock().held_by_current_thread())
            {
                g_unlocked_pdfium_entries.fetch_add(1);
            }
        }
    }
    std::pair<std::uint64_t, std::uint64_t> pdfium_entry_counts()
    {
        return {g_pdfium_entries.load(), g_unlocked_pdfium_entries.load()};
    }
    void RenderCancelToken::cancel()
    {
        cancelled_.store(true);
    }
    void RenderCancelToken::reset()
    {
        cancelled_.store(false);
    }
    bool RenderCancelToken::is_cancelled() const
    {
        return cancelled_.load();
    }
    void initialize_pdfium()
    {
        if (g_initialized.load())
        {
            return;
        }
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        if (!g_initialized.load())
        {
            note_pdfium_entry();
            FPDF_InitLibrary();
            g_initialized.store(true);
        }
    }
    void shutdown_pdfium()
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        if (g_initialized.load())
        {
            note_pdfium_entry();
            FPDF_DestroyLibrary();
            g_initialized.store(false);
        }
    }
    namespace
    {
        void append_utf8(std::string &text, unsigned int codepoint)
        {
            if (codepoint <= 0x7F)
            {
                text.push_back(static_cast<char>(codepoint));
            }
            else if (codepoint <= 0x7FF)
            {
                text.push_back(static_cast<char>(0xC0 | (codepoint >> 6)));
                text.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
            }
            else if (codepoint <= 0xFFFF)
            {
                text.push_back(static_cast<char>(0xE0 | (codepoint >> 12)));
                text.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
                text.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
            }
            else if (codepoint <= 0x10FFFF)
            {
                text.push_back(static_cast<char>(0xF0 | (codepoint >> 18)));
                text.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3F)));
                text.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
                text.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
            }
        }
        const char *describe_open_error(unsigned long code)
        {
            switch (code)
            {
            case FPDF_ERR_FILE:
                return "the file was not found or could not be opened";
            case FPDF_ERR_FORMAT:
                return "the file is not a PDF or is damaged";
            case FPDF_ERR_PASSWORD:
                return "the file needs a password";
            case FPDF_ERR_SECURITY:
                return "the file uses an unsupported security scheme";
            case FPDF_ERR_PAGE:
                return "a page was not found or is damaged";
            default:
                return "PDFium could not read the file";
            }
        }
        struct DecodedCodepoint
        {
            unsigned int value;
            bool is_pair;
        };
        DecodedCodepoint decode_utf16(unsigned int unit, unsigned int next_unit)
        {
            if (unit < 0xD800 || unit > 0xDFFF)
            {
                return {unit, false};
            }
            if (unit <= 0xDBFF && next_unit >= 0xDC00 && next_unit <= 0xDFFF)
            {
                return {0x10000 + ((unit - 0xD800) << 10) + (next_unit - 0xDC00), true};
            }
            return {'?', false};
        }
        bool is_text_separator(unsigned int codepoint)
        {
            return codepoint == 0 ||
                   codepoint == '\t' ||
                   codepoint == '\n' ||
                   codepoint == '\r' ||
                   codepoint == ' ';
        }
        bool checked_pixel_dimension(double scaled_value, bool round_up, int &result)
        {
            if (!std::isfinite(scaled_value) || scaled_value <= 0.0)
            {
                return false;
            }
            double rounded = round_up
                                 ? std::ceil(scaled_value)
                                 : std::floor(scaled_value + 0.5);
            rounded = std::max(1.0, rounded);
            if (rounded > static_cast<double>(std::numeric_limits<int>::max()))
            {
                return false;
            }
            result = static_cast<int>(rounded);
            return true;
        }
        bool checked_pixel_offset(double scaled_value, int &result)
        {
            if (!std::isfinite(scaled_value) || scaled_value < 0.0)
            {
                return false;
            }
            double rounded = std::floor(scaled_value + 0.5);
            if (rounded > static_cast<double>(std::numeric_limits<int>::max()))
            {
                return false;
            }
            result = static_cast<int>(rounded);
            return true;
        }
        bool allocate_bitmap_pixels(
            int width,
            int height,
            int &stride,
            std::vector<uint8_t> &pixels)
        {
            if (width < 1 ||
                height < 1 ||
                width > std::numeric_limits<int>::max() / 4)
            {
                return false;
            }
            stride = width * 4;
            const size_t row_bytes = static_cast<size_t>(stride);
            const size_t rows = static_cast<size_t>(height);
            if (rows > std::numeric_limits<size_t>::max() / row_bytes)
            {
                return false;
            }
            try
            {
                pixels.resize(row_bytes * rows);
            }
            catch (const std::bad_alloc &)
            {
                return false;
            }
            catch (const std::length_error &)
            {
                return false;
            }
            return true;
        }
        struct PDFiumCleanup
        {
            ~PDFiumCleanup()
            {
                PdfiumLock &lock = pdfium_lock();
                if (!lock.try_lock())
                {
                    return;
                }
                shutdown_pdfium();
                lock.unlock();
            }
        };
        static PDFiumCleanup g_cleanup;
        FPDF_BOOL need_to_pause(IFSDK_PAUSE *pause)
        {
            if (!pause || !pause->user)
            {
                return 0;
            }
            auto *token = static_cast<RenderCancelToken *>(pause->user);
            return token->is_cancelled() ? 1 : 0;
        }
        bool render_page_bitmap_progressive(
            FPDF_BITMAP bitmap,
            FPDF_PAGE page,
            int start_x,
            int start_y,
            int size_x,
            int size_y,
            int rotation,
            int flags,
            RenderCancelToken *cancel_token)
        {
            if (cancel_token && cancel_token->is_cancelled())
            {
                return false;
            }
            IFSDK_PAUSE pause{};
            pause.version = 1;
            pause.NeedToPauseNow = need_to_pause;
            pause.user = cancel_token;
            int status = FPDF_RenderPageBitmap_Start(
                bitmap,
                page,
                start_x,
                start_y,
                size_x,
                size_y,
                rotation,
                flags,
                &pause);
            while (status == FPDF_RENDER_TOBECONTINUED)
            {
                if (cancel_token && cancel_token->is_cancelled())
                {
                    break;
                }
                status = FPDF_RenderPage_Continue(page, &pause);
            }
            FPDF_RenderPage_Close(page);
            if (cancel_token && cancel_token->is_cancelled())
            {
                return false;
            }
            return status == FPDF_RENDER_DONE;
        }
    }
    PDFRenderer::PDFRenderer()
    {
        initialize_pdfium();
    }
    PDFRenderer::~PDFRenderer()
    {
        close();
    }
    PDFRenderer::PDFRenderer(PDFRenderer &&other) noexcept
        : doc_(other.doc_),
          pages_(std::move(other.pages_)),
          page_loads_(other.page_loads_),
          last_error_(std::move(other.last_error_))
    {
        other.doc_ = nullptr;
        other.pages_.clear();
    }
    PDFRenderer &PDFRenderer::operator=(PDFRenderer &&other) noexcept
    {
        if (this != &other)
        {
            close();
            doc_ = other.doc_;
            pages_ = std::move(other.pages_);
            page_loads_ = other.page_loads_;
            last_error_ = std::move(other.last_error_);
            other.doc_ = nullptr;
            other.pages_.clear();
        }
        return *this;
    }
    bool PDFRenderer::open(const std::string &path)
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        close();
        last_error_.clear();
        note_pdfium_entry();
        doc_ = FPDF_LoadDocument(path.c_str(), nullptr);
        if (doc_)
        {
            return true;
        }
        last_error_ = describe_open_error(FPDF_GetLastError());
        return false;
    }
    void *PDFRenderer::open_page(int page_index) const
    {
        last_error_.clear();
        if (!doc_)
        {
            last_error_ = "no PDF is open";
            return nullptr;
        }
        const int count = page_count();
        if (page_index < 0 || page_index >= count)
        {
            last_error_ = "page index " + std::to_string(page_index) +
                          " is out of range (" + std::to_string(count) + " pages)";
            return nullptr;
        }
        void *page = acquire_page(page_index);
        if (!page)
        {
            last_error_ = "page " + std::to_string(page_index) + " could not be loaded";
        }
        return page;
    }
    std::nullopt_t PDFRenderer::fail(const char *reason) const
    {
        last_error_ = reason;
        return std::nullopt;
    }
    void PDFRenderer::close()
    {
        if (!doc_ && pages_.empty())
        {
            return;
        }
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        close_pages();
        if (doc_)
        {
            note_pdfium_entry();
            FPDF_CloseDocument(DOC());
            doc_ = nullptr;
        }
    }
    void *PDFRenderer::acquire_page(int page_index) const
    {
        note_pdfium_entry();
        for (auto it = pages_.begin(); it != pages_.end(); ++it)
        {
            if (it->first == page_index)
            {
                const std::pair<int, void *> entry = *it;
                pages_.erase(it);
                pages_.push_back(entry);
                return entry.second;
            }
        }
        FPDF_PAGE page = FPDF_LoadPage(DOC(), page_index);
        if (!page)
        {
            return nullptr;
        }
        ++page_loads_;
        if (pages_.size() >= kLoadedPageCapacity)
        {
            FPDF_ClosePage(static_cast<FPDF_PAGE>(pages_.front().second));
            pages_.erase(pages_.begin());
        }
        pages_.emplace_back(page_index, page);
        return page;
    }
    void PDFRenderer::close_pages() const
    {
        for (const auto &entry : pages_)
        {
            note_pdfium_entry();
            FPDF_ClosePage(static_cast<FPDF_PAGE>(entry.second));
        }
        pages_.clear();
    }
    int PDFRenderer::page_loads() const
    {
        return page_loads_;
    }
    bool PDFRenderer::is_open() const
    {
        return doc_ != nullptr;
    }
    std::string PDFRenderer::get_last_error() const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        return last_error_;
    }
    int PDFRenderer::page_count() const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        if (!doc_)
        {
            return 0;
        }
        note_pdfium_entry();
        return FPDF_GetPageCount(DOC());
    }
    std::pair<double, double> PDFRenderer::page_size(int page_index) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return {0.0, 0.0};
        }
        double width = FPDF_GetPageWidth(page);
        double height = FPDF_GetPageHeight(page);
        return {width, height};
    }
    std::string PDFRenderer::page_label(int page_index) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        if (!doc_ || page_index < 0 || page_index >= page_count())
        {
            return {};
        }
        note_pdfium_entry();
        unsigned long len = FPDF_GetPageLabel(DOC(), page_index, nullptr, 0);
        if (len <= 2)
        {
            return {};
        }
        std::vector<char> buf(len);
        FPDF_GetPageLabel(DOC(), page_index, buf.data(), len);
        const unsigned long unit_count = len / 2;
        auto unit_at = [&buf](unsigned long index)
        {
            const unsigned int lo = static_cast<unsigned char>(buf[index * 2]);
            const unsigned int hi = static_cast<unsigned char>(buf[index * 2 + 1]);
            return lo | (hi << 8);
        };
        std::string result;
        for (unsigned long i = 0; i < unit_count; ++i)
        {
            const unsigned int unit = unit_at(i);
            if (unit == 0)
            {
                break;
            }
            const DecodedCodepoint decoded =
                decode_utf16(unit, i + 1 < unit_count ? unit_at(i + 1) : 0);
            if (decoded.is_pair)
            {
                ++i;
            }
            append_utf8(result, decoded.value);
        }
        return result;
    }
    std::optional<PageInfo> PDFRenderer::page_info(int page_index) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!doc_ || page_index < 0 || page_index >= page_count())
        {
            return std::nullopt;
        }
        double media_w = 0.0, media_h = 0.0;
        note_pdfium_entry();
        if (!FPDF_GetPageSizeByIndex(DOC(), page_index, &media_w, &media_h))
        {
            return fail("the page size could not be read");
        }
        int intrinsic_rotation = 0;
        double effective_w = media_w;
        double effective_h = media_h;
        double crop_w = 0.0;
        double crop_h = 0.0;
        if (page)
        {
            int raw = FPDFPage_GetRotation(page);
            FS_RECTF bbox;
            if (FPDF_GetPageBoundingBox(page, &bbox))
            {
                crop_w = bbox.right - bbox.left;
                crop_h = bbox.top - bbox.bottom;
            }
            effective_w = FPDF_GetPageWidth(page);
            effective_h = FPDF_GetPageHeight(page);
            switch (raw & 3)
            {
            case 1:
                intrinsic_rotation = 90;
                break;
            case 2:
                intrinsic_rotation = 180;
                break;
            case 3:
                intrinsic_rotation = 270;
                break;
            default:
                intrinsic_rotation = 0;
                break;
            }
        }
        PageInfo info;
        info.media_width_pts = media_w;
        info.media_height_pts = media_h;
        info.intrinsic_rotation = intrinsic_rotation;
        info.crop_width_pts = crop_w;
        info.crop_height_pts = crop_h;
        info.effective_width_pts = effective_w;
        info.effective_height_pts = effective_h;
        info.page_label = page_label(page_index);
        return info;
    }
    std::vector<PageInfo> PDFRenderer::all_page_info() const
    {
        std::vector<PageInfo> result;
        if (!doc_)
        {
            return result;
        }
        const int n = page_count();
        result.reserve(static_cast<size_t>(n));
        for (int i = 0; i < n; ++i)
        {
            auto info = page_info(i);
            if (info)
            {
                result.push_back(*info);
            }
        }
        return result;
    }
    std::vector<std::tuple<float, float, float, float>> PDFRenderer::extract_path_segments(
        int page_index) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        std::vector<std::tuple<float, float, float, float>> result;
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return result;
        }
        const int object_count = FPDFPage_CountObjects(page);
        for (int object_index = 0; object_index < object_count; ++object_index)
        {
            FPDF_PAGEOBJECT object = FPDFPage_GetObject(page, object_index);
            if (!object || FPDFPageObj_GetType(object) != FPDF_PAGEOBJ_PATH)
            {
                continue;
            }
            FS_MATRIX matrix{1.0f, 0.0f, 0.0f, 1.0f, 0.0f, 0.0f};
            FPDFPageObj_GetMatrix(object, &matrix);
            auto map_point = [&matrix](float x, float y)
            {
                return std::pair<float, float>{
                    matrix.a * x + matrix.c * y + matrix.e,
                    matrix.b * x + matrix.d * y + matrix.f,
                };
            };
            const int segment_count = FPDFPath_CountSegments(object);
            bool has_current = false;
            bool has_subpath_start = false;
            float current_x = 0.0f;
            float current_y = 0.0f;
            float subpath_start_x = 0.0f;
            float subpath_start_y = 0.0f;
            for (int segment_index = 0; segment_index < segment_count; ++segment_index)
            {
                FPDF_PATHSEGMENT segment = FPDFPath_GetPathSegment(
                    object, segment_index);
                if (!segment)
                {
                    continue;
                }
                float x = 0.0f;
                float y = 0.0f;
                if (!FPDFPathSegment_GetPoint(segment, &x, &y))
                {
                    continue;
                }
                auto [mapped_x, mapped_y] = map_point(x, y);
                if (!std::isfinite(mapped_x) || !std::isfinite(mapped_y))
                {
                    continue;
                }
                const int type = FPDFPathSegment_GetType(segment);
                if (type == FPDF_SEGMENT_MOVETO)
                {
                    current_x = mapped_x;
                    current_y = mapped_y;
                    subpath_start_x = mapped_x;
                    subpath_start_y = mapped_y;
                    has_current = true;
                    has_subpath_start = true;
                }
                else if (type == FPDF_SEGMENT_LINETO)
                {
                    if (has_current)
                    {
                        result.emplace_back(current_x, current_y, mapped_x, mapped_y);
                    }
                    current_x = mapped_x;
                    current_y = mapped_y;
                    has_current = true;
                }
                else
                {
                    current_x = mapped_x;
                    current_y = mapped_y;
                    has_current = true;
                }
                if (
                    FPDFPathSegment_GetClose(segment) &&
                    has_current &&
                    has_subpath_start &&
                    (current_x != subpath_start_x || current_y != subpath_start_y))
                {
                    result.emplace_back(
                        current_x,
                        current_y,
                        subpath_start_x,
                        subpath_start_y);
                    current_x = subpath_start_x;
                    current_y = subpath_start_y;
                }
            }
        }
        return result;
    }
    namespace
    {
        constexpr int kMaxFormDepth = 16;
        constexpr std::size_t kMaxDashEntries = 32;
        constexpr int kMinCurvePieces = 2;
        constexpr int kMaxCurvePieces = 32;
        constexpr float kCurvePieceLengthPts = 2.0f;
        struct Affine
        {
            double a;
            double b;
            double c;
            double d;
            double e;
            double f;
        };
        Affine compose(const Affine &inner, const Affine &outer)
        {
            return Affine{
                inner.a * outer.a + inner.b * outer.c,
                inner.a * outer.b + inner.b * outer.d,
                inner.c * outer.a + inner.d * outer.c,
                inner.c * outer.b + inner.d * outer.d,
                inner.e * outer.a + inner.f * outer.c + outer.e,
                inner.e * outer.b + inner.f * outer.d + outer.f,
            };
        }
        Affine object_matrix(FPDF_PAGEOBJECT object)
        {
            FS_MATRIX matrix{1.0f, 0.0f, 0.0f, 1.0f, 0.0f, 0.0f};
            if (!FPDFPageObj_GetMatrix(object, &matrix))
            {
                return Affine{1.0, 0.0, 0.0, 1.0, 0.0, 0.0};
            }
            return Affine{matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f};
        }
        uint32_t pack_rgba(unsigned int r, unsigned int g, unsigned int b, unsigned int a)
        {
            return ((r & 0xFFu) << 24) | ((g & 0xFFu) << 16) | ((b & 0xFFu) << 8) | (a & 0xFFu);
        }
        struct PathStyle
        {
            float stroke_width;
            std::vector<float> dash;
            uint32_t stroke_rgba;
            uint32_t fill_rgba;
            bool stroked;
            bool filled;
        };
        PathStyle path_style(FPDF_PAGEOBJECT object, const Affine &world)
        {
            PathStyle style{0.0f, {}, 0u, 0u, false, false};
            const double scale = std::sqrt(std::fabs(world.a * world.d - world.b * world.c));
            float width = 0.0f;
            if (FPDFPageObj_GetStrokeWidth(object, &width) && std::isfinite(width))
            {
                style.stroke_width = static_cast<float>(std::fabs(width) * scale);
            }
            const int dash_count = FPDFPageObj_GetDashCount(object);
            if (dash_count > 0)
            {
                std::vector<float> dash(static_cast<size_t>(dash_count), 0.0f);
                if (FPDFPageObj_GetDashArray(object, dash.data(), dash.size()))
                {
                    dash.resize(std::min(dash.size(), kMaxDashEntries));
                    for (float value : dash)
                    {
                        style.dash.push_back(
                            std::isfinite(value) ? static_cast<float>(std::fabs(value) * scale) : 0.0f);
                    }
                }
            }
            unsigned int r = 0;
            unsigned int g = 0;
            unsigned int b = 0;
            unsigned int a = 0;
            if (FPDFPageObj_GetStrokeColor(object, &r, &g, &b, &a))
            {
                style.stroke_rgba = pack_rgba(r, g, b, a);
            }
            if (FPDFPageObj_GetFillColor(object, &r, &g, &b, &a))
            {
                style.fill_rgba = pack_rgba(r, g, b, a);
            }
            int fill_mode = 0;
            FPDF_BOOL stroke = 0;
            if (FPDFPath_GetDrawMode(object, &fill_mode, &stroke))
            {
                style.filled = fill_mode != 0;
                style.stroked = stroke != 0;
            }
            return style;
        }
        class PathCollector
        {
        public:
            PathCollector(PDFPathExtraction &out, std::size_t max_items, const std::optional<PathBox> &box)
                : out_(out), max_items_(max_items), box_(normalized(box)) {}
            static std::optional<PathBox> normalized(const std::optional<PathBox> &box)
            {
                if (!box)
                {
                    return box;
                }
                const auto [left, bottom, right, top] = *box;
                if (!std::isfinite(left) || !std::isfinite(bottom) || !std::isfinite(right) || !std::isfinite(top))
                {
                    throw std::invalid_argument("box must be four finite numbers");
                }
                return PathBox{std::min(left, right), std::min(bottom, top), std::max(left, right), std::max(bottom, top)};
            }
            bool outside(float left, float bottom, float right, float top) const
            {
                if (!box_)
                {
                    return false;
                }
                const auto [box_left, box_bottom, box_right, box_top] = *box_;
                return right < box_left || left > box_right || top < box_bottom || bottom > box_top;
            }
            bool object_outside(FPDF_PAGEOBJECT object) const
            {
                float left = 0.0f;
                float bottom = 0.0f;
                float right = 0.0f;
                float top = 0.0f;
                if (!box_ || !FPDFPageObj_GetBounds(object, &left, &bottom, &right, &top))
                {
                    return false;
                }
                return outside(left, bottom, right, top);
            }
            bool full() const
            {
                return out_.items.size() >= max_items_;
            }
            void collect(FPDF_PAGEOBJECT object, const Affine &parent, const std::string &object_id, int depth)
            {
                if (out_.truncated)
                {
                    return;
                }
                const int type = FPDFPageObj_GetType(object);
                if (type == FPDF_PAGEOBJ_FORM)
                {
                    if (depth >= kMaxFormDepth)
                    {
                        return;
                    }
                    const Affine world = compose(object_matrix(object), parent);
                    const int count = FPDFFormObj_CountObjects(object);
                    for (int index = 0; index < count; ++index)
                    {
                        FPDF_PAGEOBJECT child = FPDFFormObj_GetObject(object, static_cast<unsigned long>(index));
                        if (child)
                        {
                            collect(child, world, object_id + "." + std::to_string(index), depth + 1);
                        }
                    }
                    return;
                }
                if (type == FPDF_PAGEOBJ_PATH)
                {
                    collect_path(object, compose(object_matrix(object), parent), object_id);
                }
            }

        private:
            void collect_path(FPDF_PAGEOBJECT object, const Affine &world, const std::string &object_id)
            {
                const PathStyle style = path_style(object, world);
                auto map_point = [&world](float x, float y)
                {
                    return std::pair<float, float>{
                        static_cast<float>(world.a * x + world.c * y + world.e),
                        static_cast<float>(world.b * x + world.d * y + world.f),
                    };
                };
                const int segment_count = FPDFPath_CountSegments(object);
                bool has_current = false;
                float current_x = 0.0f;
                float current_y = 0.0f;
                float start_x = 0.0f;
                float start_y = 0.0f;
                int subpath = -1;
                int emitted = 0;
                std::size_t subpath_first = out_.items.size();
                bool subpath_closed = false;
                bool starts_after_close = false;
                std::vector<std::pair<float, float>> controls;
                auto begin_subpath_after_close = [&]()
                {
                    if (starts_after_close)
                    {
                        ++subpath;
                        starts_after_close = false;
                    }
                };
                auto finish_subpath = [&]()
                {
                    if (subpath_first < out_.items.size())
                    {
                        const bool ends_at_start = current_x == start_x && current_y == start_y;
                        if (subpath_closed || ends_at_start)
                        {
                            for (std::size_t index = subpath_first; index < out_.items.size(); ++index)
                            {
                                out_.items[index].closed = true;
                            }
                        }
                    }
                    subpath_first = out_.items.size();
                    subpath_closed = false;
                };
                auto emit = [&](float x1, float y1, float x2, float y2, bool curve)
                {
                    if (x1 == x2 && y1 == y2)
                    {
                        return;
                    }
                    const int piece_index = emitted++;
                    if (outside(std::min(x1, x2), std::min(y1, y2), std::max(x1, x2), std::max(y1, y2)))
                    {
                        return;
                    }
                    if (full())
                    {
                        out_.truncated = true;
                        return;
                    }
                    PDFPathItem item;
                    item.x1 = x1;
                    item.y1 = y1;
                    item.x2 = x2;
                    item.y2 = y2;
                    item.stroke_width = style.stroke_width;
                    item.dash = style.dash;
                    item.stroke_rgba = style.stroke_rgba;
                    item.fill_rgba = style.fill_rgba;
                    item.stroked = style.stroked;
                    item.filled = style.filled;
                    item.curve = curve;
                    item.closed = false;
                    item.object_id = object_id;
                    item.subpath_index = subpath < 0 ? 0 : subpath;
                    item.segment_index = piece_index;
                    out_.items.push_back(std::move(item));
                };
                for (int segment_index = 0; segment_index < segment_count; ++segment_index)
                {
                    FPDF_PATHSEGMENT segment = FPDFPath_GetPathSegment(object, segment_index);
                    if (!segment)
                    {
                        continue;
                    }
                    float x = 0.0f;
                    float y = 0.0f;
                    if (!FPDFPathSegment_GetPoint(segment, &x, &y))
                    {
                        continue;
                    }
                    auto [mapped_x, mapped_y] = map_point(x, y);
                    if (!std::isfinite(mapped_x) || !std::isfinite(mapped_y))
                    {
                        continue;
                    }
                    const int type = FPDFPathSegment_GetType(segment);
                    if (type == FPDF_SEGMENT_MOVETO)
                    {
                        finish_subpath();
                        starts_after_close = false;
                        controls.clear();
                        ++subpath;
                        current_x = start_x = mapped_x;
                        current_y = start_y = mapped_y;
                        has_current = true;
                    }
                    else if (type == FPDF_SEGMENT_LINETO)
                    {
                        controls.clear();
                        begin_subpath_after_close();
                        if (has_current)
                        {
                            emit(current_x, current_y, mapped_x, mapped_y, false);
                        }
                        current_x = mapped_x;
                        current_y = mapped_y;
                        has_current = true;
                    }
                    else if (type == FPDF_SEGMENT_BEZIERTO)
                    {
                        controls.emplace_back(mapped_x, mapped_y);
                        if (controls.size() < 3)
                        {
                            continue;
                        }
                        begin_subpath_after_close();
                        if (has_current)
                        {
                            flatten(current_x, current_y, controls, emit);
                        }
                        controls.clear();
                        current_x = mapped_x;
                        current_y = mapped_y;
                        has_current = true;
                    }
                    else
                    {
                        controls.clear();
                        current_x = mapped_x;
                        current_y = mapped_y;
                        has_current = true;
                    }
                    if (FPDFPathSegment_GetClose(segment) && has_current)
                    {
                        if (current_x != start_x || current_y != start_y)
                        {
                            emit(current_x, current_y, start_x, start_y, false);
                        }
                        current_x = start_x;
                        current_y = start_y;
                        subpath_closed = true;
                        finish_subpath();
                        starts_after_close = true;
                    }
                }
                finish_subpath();
            }
            template <typename Emit>
            static void flatten(
                float x0,
                float y0,
                const std::vector<std::pair<float, float>> &controls,
                Emit &emit)
            {
                const auto [x1, y1] = controls[0];
                const auto [x2, y2] = controls[1];
                const auto [x3, y3] = controls[2];
                const double polygon = std::hypot(x1 - x0, y1 - y0) + std::hypot(x2 - x1, y2 - y1) + std::hypot(x3 - x2, y3 - y2);
                const int pieces = std::clamp(
                    static_cast<int>(std::ceil(polygon / kCurvePieceLengthPts)),
                    kMinCurvePieces,
                    kMaxCurvePieces);
                float previous_x = x0;
                float previous_y = y0;
                for (int piece = 1; piece <= pieces; ++piece)
                {
                    const double t = static_cast<double>(piece) / pieces;
                    const double u = 1.0 - t;
                    float x = x3;
                    float y = y3;
                    if (piece < pieces)
                    {
                        x = static_cast<float>(u * u * u * x0 + 3.0 * u * u * t * x1 + 3.0 * u * t * t * x2 + t * t * t * x3);
                        y = static_cast<float>(u * u * u * y0 + 3.0 * u * u * t * y1 + 3.0 * u * t * t * y2 + t * t * t * y3);
                    }
                    emit(previous_x, previous_y, x, y, true);
                    previous_x = x;
                    previous_y = y;
                }
            }
            PDFPathExtraction &out_;
            std::size_t max_items_;
            std::optional<PathBox> box_;
        };
    }
    PDFPathExtraction PDFRenderer::extract_path_items(
        int page_index,
        std::size_t max_items,
        std::optional<PathBox> box) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        PDFPathExtraction result{{}, false};
        PathCollector collector(result, max_items, box);
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return result;
        }
        const Affine identity{1.0, 0.0, 0.0, 1.0, 0.0, 0.0};
        const int object_count = FPDFPage_CountObjects(page);
        for (int object_index = 0; object_index < object_count && !result.truncated; ++object_index)
        {
            FPDF_PAGEOBJECT object = FPDFPage_GetObject(page, object_index);
            if (object && !collector.object_outside(object))
            {
                collector.collect(object, identity, std::to_string(object_index), 0);
            }
        }
        return result;
    }
    std::vector<PDFTextRun> PDFRenderer::extract_text_runs(int page_index) const
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        std::vector<PDFTextRun> result;
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return result;
        }
        FPDF_TEXTPAGE text_page = FPDFText_LoadPage(page);
        if (!text_page)
        {
            last_error_ = "the page text could not be read";
            return result;
        }
        PDFTextRun current;
        current.page_index = page_index;
        bool has_current = false;
        auto finish_run = [&]()
        {
            if (has_current && !current.text.empty())
            {
                result.push_back(current);
            }
            current = PDFTextRun{};
            current.page_index = page_index;
            has_current = false;
        };
        const int char_count = FPDFText_CountChars(text_page);
        for (int char_index = 0; char_index < char_count; ++char_index)
        {
            const DecodedCodepoint decoded = decode_utf16(
                FPDFText_GetUnicode(text_page, char_index),
                char_index + 1 < char_count ? FPDFText_GetUnicode(text_page, char_index + 1) : 0);
            if (is_text_separator(decoded.value))
            {
                finish_run();
                continue;
            }
            double left = 0.0;
            double right = 0.0;
            double bottom = 0.0;
            double top = 0.0;
            const bool has_box =
                FPDFText_GetCharBox(text_page, char_index, &left, &right, &bottom, &top);
            if (decoded.is_pair)
            {
                ++char_index;
                double next_left = 0.0;
                double next_right = 0.0;
                double next_bottom = 0.0;
                double next_top = 0.0;
                if (has_box &&
                    FPDFText_GetCharBox(
                        text_page, char_index, &next_left, &next_right, &next_bottom, &next_top))
                {
                    left = std::min(left, next_left);
                    right = std::max(right, next_right);
                    bottom = std::min(bottom, next_bottom);
                    top = std::max(top, next_top);
                }
            }
            if (!has_box)
            {
                finish_run();
                continue;
            }
            if (right <= left || top <= bottom)
            {
                finish_run();
                continue;
            }
            if (!has_current)
            {
                current.text.clear();
                current.chars.clear();
                current.left = left;
                current.right = right;
                current.bottom = bottom;
                current.top = top;
                current.page_index = page_index;
                has_current = true;
            }
            else
            {
                current.left = std::min(current.left, left);
                current.right = std::max(current.right, right);
                current.bottom = std::min(current.bottom, bottom);
                current.top = std::max(current.top, top);
            }
            std::string char_text;
            append_utf8(char_text, decoded.value);
            current.text += char_text;
            current.chars.push_back(
                PDFTextChar{
                    char_text,
                    left,
                    right,
                    bottom,
                    top,
                    page_index,
                });
        }
        finish_run();
        FPDFText_ClosePage(text_page);
        return result;
    }
    static int normalize_user_rotation_deg(int rotation_deg)
    {
        int r = ((rotation_deg % 360) + 360) % 360;
        return (r / 90) & 3;
    }
    std::optional<RenderedPage> PDFRenderer::render_page(
        int page_index,
        float scale,
        int rotation)
    {
        return render_page_impl(page_index, scale, rotation, nullptr);
    }
    std::optional<RenderedPage> PDFRenderer::render_page_cancellable(
        int page_index,
        float scale,
        int rotation,
        RenderCancelToken &cancel_token)
    {
        return render_page_impl(page_index, scale, rotation, &cancel_token);
    }
    std::optional<RenderedPage> PDFRenderer::render_page_impl(
        int page_index,
        float scale,
        int rotation,
        RenderCancelToken *cancel_token)
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return std::nullopt;
        }
        if (!std::isfinite(scale) || scale <= 0.0f)
        {
            return fail("the render scale must be finite and positive");
        }
        if (cancel_token && cancel_token->is_cancelled())
        {
            return fail("the render was cancelled");
        }
        rotation = normalize_user_rotation_deg(rotation);
        double pdf_width = FPDF_GetPageWidth(page);
        double pdf_height = FPDF_GetPageHeight(page);
        int render_width = 0;
        int render_height = 0;
        if (!checked_pixel_dimension(pdf_width * scale, false, render_width) ||
            !checked_pixel_dimension(pdf_height * scale, false, render_height))
        {
            return fail("the rendered page would have an invalid size");
        }
        if (rotation == 1 || rotation == 3)
        {
            std::swap(render_width, render_height);
        }
        int stride = 0;
        std::vector<uint8_t> pixels;
        if (!allocate_bitmap_pixels(
                render_width, render_height, stride, pixels))
        {
            return fail("there is not enough memory for the rendered page");
        }
        FPDF_BITMAP bitmap = FPDFBitmap_CreateEx(
            render_width, render_height,
            FPDFBitmap_BGRA,
            pixels.data(),
            stride);
        if (!bitmap)
        {
            return fail("PDFium could not create the image");
        }
        FPDFBitmap_FillRect(bitmap, 0, 0, render_width, render_height, 0xFFFFFFFF);
        bool rendered = render_page_bitmap_progressive(
            bitmap,
            page,
            0, 0,
            render_width,
            render_height,
            rotation,
            FPDF_ANNOT | FPDF_LCD_TEXT,
            cancel_token);
        FPDFBitmap_Destroy(bitmap);
        if (!rendered)
        {
            return fail(cancel_token && cancel_token->is_cancelled()
                            ? "the render was cancelled"
                            : "PDFium could not render the page");
        }
        RenderedPage result;
        result.pixels = std::move(pixels);
        result.width = render_width;
        result.height = render_height;
        result.stride = stride;
        return result;
    }
    std::optional<RenderedPage> PDFRenderer::render_page_frame(
        int page_index,
        float scale,
        double frame_x_pts,
        double frame_y_pts,
        double frame_w_pts,
        double frame_h_pts,
        int rotation)
    {
        return render_page_frame_impl(
            page_index,
            scale,
            frame_x_pts,
            frame_y_pts,
            frame_w_pts,
            frame_h_pts,
            rotation,
            nullptr);
    }
    std::optional<RenderedPage> PDFRenderer::render_page_frame_cancellable(
        int page_index,
        float scale,
        double frame_x_pts,
        double frame_y_pts,
        double frame_w_pts,
        double frame_h_pts,
        int rotation,
        RenderCancelToken &cancel_token)
    {
        return render_page_frame_impl(
            page_index,
            scale,
            frame_x_pts,
            frame_y_pts,
            frame_w_pts,
            frame_h_pts,
            rotation,
            &cancel_token);
    }
    std::optional<RenderedPage> PDFRenderer::render_page_frame_impl(
        int page_index,
        float scale,
        double frame_x_pts,
        double frame_y_pts,
        double frame_w_pts,
        double frame_h_pts,
        int rotation,
        RenderCancelToken *cancel_token)
    {
        const std::lock_guard<PdfiumLock> guard(pdfium_lock());
        FPDF_PAGE page = static_cast<FPDF_PAGE>(open_page(page_index));
        if (!page)
        {
            return std::nullopt;
        }
        if (!std::isfinite(scale) ||
            !std::isfinite(frame_x_pts) ||
            !std::isfinite(frame_y_pts) ||
            !std::isfinite(frame_w_pts) ||
            !std::isfinite(frame_h_pts) ||
            scale <= 0.0f ||
            frame_w_pts <= 0.0 ||
            frame_h_pts <= 0.0)
        {
            return fail("the render frame must be finite and positive");
        }
        const double frame_right = frame_x_pts + frame_w_pts;
        const double frame_bottom = frame_y_pts + frame_h_pts;
        if (!std::isfinite(frame_right) || !std::isfinite(frame_bottom))
        {
            return fail("the render frame must be finite and positive");
        }
        if (cancel_token && cancel_token->is_cancelled())
        {
            return fail("the render was cancelled");
        }
        rotation = normalize_user_rotation_deg(rotation);
        double page_w = FPDF_GetPageWidth(page);
        double page_h = FPDF_GetPageHeight(page);
        if (!std::isfinite(page_w) ||
            !std::isfinite(page_h) ||
            page_w <= 0.0 ||
            page_h <= 0.0)
        {
            return fail("the page has an invalid size");
        }
        double canvas_w = (rotation == 1 || rotation == 3) ? page_h : page_w;
        double canvas_h = (rotation == 1 || rotation == 3) ? page_w : page_h;
        double left = std::max(0.0, frame_x_pts);
        double top = std::max(0.0, frame_y_pts);
        double right = std::min(canvas_w, frame_right);
        double bottom = std::min(canvas_h, frame_bottom);
        double clipped_w = right - left;
        double clipped_h = bottom - top;
        if (clipped_w <= 0.0 || clipped_h <= 0.0)
        {
            return fail("the render frame is outside the page");
        }
        int render_width = 0;
        int render_height = 0;
        int full_w = 0;
        int full_h = 0;
        if (!checked_pixel_dimension(clipped_w * scale, true, render_width) ||
            !checked_pixel_dimension(clipped_h * scale, true, render_height) ||
            !checked_pixel_dimension(page_w * scale, false, full_w) ||
            !checked_pixel_dimension(page_h * scale, false, full_h))
        {
            return fail("the rendered page would have an invalid size");
        }
        if (rotation == 1 || rotation == 3)
        {
            std::swap(full_w, full_h);
        }
        int offset_x = 0;
        int offset_y = 0;
        int stride = 0;
        std::vector<uint8_t> pixels;
        if (!checked_pixel_offset(left * scale, offset_x) ||
            !checked_pixel_offset(top * scale, offset_y) ||
            !allocate_bitmap_pixels(
                render_width, render_height, stride, pixels))
        {
            return fail("there is not enough memory for the rendered page");
        }
        FPDF_BITMAP bitmap = FPDFBitmap_CreateEx(
            render_width, render_height,
            FPDFBitmap_BGRA,
            pixels.data(),
            stride);
        if (!bitmap)
        {
            return fail("PDFium could not create the image");
        }
        FPDFBitmap_FillRect(bitmap, 0, 0, render_width, render_height, 0xFFFFFFFF);
        bool rendered = render_page_bitmap_progressive(
            bitmap,
            page,
            -offset_x, -offset_y,
            full_w,
            full_h,
            rotation,
            FPDF_ANNOT | FPDF_LCD_TEXT,
            cancel_token);
        FPDFBitmap_Destroy(bitmap);
        if (!rendered)
        {
            return fail(cancel_token && cancel_token->is_cancelled()
                            ? "the render was cancelled"
                            : "PDFium could not render the page");
        }
        RenderedPage result;
        result.pixels = std::move(pixels);
        result.width = render_width;
        result.height = render_height;
        result.stride = stride;
        return result;
    }
}
