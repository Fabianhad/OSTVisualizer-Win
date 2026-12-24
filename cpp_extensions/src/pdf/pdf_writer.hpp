#pragma once
#include <string>
#include <vector>
#include <array>
#include <cstdint>
#include "bluebeam_annotation.hpp"
namespace ost_pdf_writer
{
    class PDFWriter
    {
    public:
        PDFWriter();
        ~PDFWriter();
        using AnnotationCaptionData = BluebeamCaption;
        bool copy_page(const std::string &source_pdf,
                       int page_index,
                       const std::string &output_pdf);
        struct PolygonAnnotationData
        {
            std::vector<std::array<double, 2>> vertices;
            std::vector<std::vector<std::array<double, 2>>> holes;
            std::string label;
            std::array<uint8_t, 3> color;
            double fill_opacity;
            double area_sf;
            double scale_factor1;
            double scale_factor2;
            double depth;
            AnnotationCaptionData caption;
        };
        struct ArrowAnnotationData
        {
            double x1;
            double y1;
            double x2;
            double y2;
            std::array<uint8_t, 3> color;
            double width;
        };
        struct RectAnnotationData
        {
            double min_x;
            double min_y;
            double max_x;
            double max_y;
            std::array<uint8_t, 3> color;
            double width;
        };
        struct LineAnnotationData
        {
            double x1;
            double y1;
            double x2;
            double y2;
            std::array<uint8_t, 3> color;
            double width;
        };
        struct DimensionAnnotationData
        {
            double x1;
            double y1;
            double x2;
            double y2;
            std::array<uint8_t, 3> color;
            double width;
            std::string content;
            double font_size;
            double label_angle;
            bool is_mirrored;
            double scale_factor1;
            double scale_factor2;
        };
        struct OvalAnnotationData
        {
            double center_x;
            double center_y;
            double x_axis_dx;
            double x_axis_dy;
            double y_axis_dx;
            double y_axis_dy;
            std::array<uint8_t, 3> color;
            double width;
        };
        struct PolygonAnnotationAnnotData
        {
            std::vector<std::array<double, 2>> vertices;
            std::array<uint8_t, 3> color;
            double width;
            bool is_cloud;
        };
        struct InkAnnotationData
        {
            std::vector<std::vector<std::array<double, 2>>> strokes;
            std::array<uint8_t, 3> color;
            double width;
        };
        struct TextAnnotationData
        {
            double min_x;
            double min_y;
            double max_x;
            double max_y;
            std::string content;
            double font_size;
            std::array<uint8_t, 3> color;
            std::string text_align;
            double angle;
        };
        struct HighlightAnnotationData
        {
            std::vector<std::array<std::array<double, 2>, 8>> paths;
            std::array<uint8_t, 3> color;
            double opacity;
            std::string content;
        };
        struct PDFPageGeometryData
        {
            std::array<double, 4> media_box;
            std::array<double, 4> crop_box;
            std::array<double, 4> visible_box;
            double user_unit;
            int rotation;
            PDFPageGeometryData()
                : media_box{0.0, 0.0, 0.0, 0.0},
                  crop_box{0.0, 0.0, 0.0, 0.0},
                  visible_box{0.0, 0.0, 0.0, 0.0},
                  user_unit(1.0),
                  rotation(0) {}
        };
        struct PageExportData
        {
            std::string source_pdf;
            int page_index;
            std::vector<PolygonAnnotationData> takeoffs;
            std::vector<ArrowAnnotationData> arrows;
            std::vector<RectAnnotationData> rects;
            std::vector<LineAnnotationData> lines;
            std::vector<DimensionAnnotationData> dimensions;
            std::vector<OvalAnnotationData> ovals;
            std::vector<PolygonAnnotationAnnotData> polygons;
            std::vector<InkAnnotationData> inks;
            std::vector<TextAnnotationData> texts;
            std::vector<HighlightAnnotationData> highlights;
            double page_width;
            double page_height;
            double source_width;
            double source_height;
            double user_unit;
            int rotation;
            bool flip_x;
            bool flip_y;
            bool is_blank;
            std::string overlay_pdf;
            int overlay_page_index;
            double overlay_width;
            double overlay_height;
            std::array<double, 6> overlay_matrix;
            bool tint_layers;
            std::array<int, 3> base_tint_rgb;
            std::array<int, 3> overlay_tint_rgb;
            std::string overlay_blend_mode;
            std::string base_layer_name;
            std::string overlay_layer_name;
            PageExportData()
                : source_pdf(""), page_index(0), page_width(0.0), page_height(0.0),
                  source_width(0.0), source_height(0.0), user_unit(1.0), rotation(0),
                  flip_x(false), flip_y(false), is_blank(false),
                  overlay_pdf(""), overlay_page_index(0),
                  overlay_width(0.0), overlay_height(0.0),
                  overlay_matrix{1.0, 0.0, 0.0, 1.0, 0.0, 0.0},
                  tint_layers(false), base_tint_rgb{0, 0, 0},
                  overlay_tint_rgb{0, 0, 0}, overlay_blend_mode("Normal"),
                  base_layer_name(""), overlay_layer_name("") {}
        };
        bool merge_pages_with_annotations(const std::vector<PageExportData> &pages,
                                          const std::string &output_pdf);
        std::string get_last_error() const { return last_error_; }
        std::vector<PDFPageGeometryData> get_page_geometries(const std::string &pdf_path);

    private:
        std::string last_error_;
        void set_error(const std::string &error);
    };
}
