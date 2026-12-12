from datetime import datetime
from html import escape
from PySide6 import QtCore, QtWidgets
from ...application.interfaces.i_window_icon_provider import IWindowIconProvider
from ...application.services.update_check_service import UpdateCheckService
from ..config import (
    ABOUT_WINDOW_HEIGHT,
    ABOUT_WINDOW_WIDTH,
    DIALOG_BUTTON_WIDTH,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ..utils.theme import get_dialog_header_font
from ..utils.windows import remove_minimize_maximize
from ..visualization.assets.tower_crane_models import tower_crane_kits
from ..texts import (
    ABOUT_DIALOG_BUTTON_CLOSE,
    ABOUT_DIALOG_HEADER_AUTHOR_NOTICE,
    ABOUT_DIALOG_HEADER_LIBRARY,
    ABOUT_DIALOG_HEADER_LICENSE,
    ABOUT_DIALOG_ITEMS_HIGHLIGHTS,
    ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES,
    ABOUT_DIALOG_LABEL_COPYRIGHT,
    ABOUT_DIALOG_LABEL_CREATED_BY,
    ABOUT_DIALOG_LABEL_CREATOR,
    ABOUT_DIALOG_LABEL_DESCRIPTION,
    ABOUT_DIALOG_LABEL_ELASTIC_LICENSE,
    ABOUT_DIALOG_LABEL_LEARN_MORE_ABOUT_OST_VISUALIZER,
    ABOUT_DIALOG_LABEL_MODEL_CREDIT,
    ABOUT_DIALOG_LABEL_VERSION,
    ABOUT_DIALOG_TITLE_3D_MODELS,
    ABOUT_DIALOG_TITLE_ABOUT_OST_VISUALIZER,
    ABOUT_DIALOG_TITLE_CREDITS,
    ABOUT_DIALOG_TITLE_HIGHLIGHTS,
    ABOUT_DIALOG_TITLE_THIRD_PARTY_LIBRARIES,
    MAIN_WINDOW_TITLE,
)

_ELASTIC_LICENSE_URL = "https://www.elastic.co/licensing/elastic-license"
_ABOUT_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <style>
      body {
        font-family: "Segoe UI", system-ui, -apple-system, BlinkMacSystemFont,
          sans-serif;
        margin: 0;
        padding: 0;
        line-height: 1.5;
      }
      main {
        padding: 0;
      }
      h1 {
        font-size: 1.4rem;
        margin-bottom: 0.4rem;
      }
      h2 {
        font-size: 1.1rem;
        margin-top: 1.4rem;
        margin-bottom: 0.4rem;
      }
      p {
        margin: 0.3rem 0;
      }
      ul {
        margin: 0.4rem 0 0.4rem 1.2rem;
      }
      a {
        color: inherit;
      }
      .meta {
        font-size: 0.9rem;
      }
      table {
        font-size: 0.85rem;
        border-collapse: collapse;
        width: 100%;
      }
      th {
        text-align: left;
        border-bottom: 1px solid #555;
        padding: 3px 4px;
      }
      td {
        padding: 3px 4px;
      }
      tr.alt {
        background-color: rgba(255, 255, 255, 0.04);
      }
    </style>
  </head>
  <body>
    <main>
      <h1>{{app_name}}</h1>
      <p class="meta">{{version}}</p>
      <p>{{description}}</p>
      <p class="meta"><a href="https://fabianhad.com/ost3d/">fabianhad.com/ost3d</a></p>
      <h2>{{highlights_title}}</h2>
      <ul>
{{highlights}}
      </ul>
      <h2>{{credits_title}}</h2>
      <p>{{created_by}}</p>
      <p>{{copyright}}</p>
      <h2>{{libraries_title}}</h2>
      <table cellpadding="2" cellspacing="0">
        <tr>
          <th>{{library_header}}</th><th>{{license_header}}</th><th>{{notice_header}}</th>
        </tr>
{{libraries}}
      </table>
      <h2>{{models_title}}</h2>
{{models}}
    </main>
  </body>
</html>"""


def _link(text: str, url: str) -> str:
    return f'<a href="{escape(url, quote=True)}">{escape(text)}</a>'


def model_credits_html() -> str:
    paragraphs = []
    for kit in tower_crane_kits():
        credit = kit.credit
        text = escape(ABOUT_DIALOG_LABEL_MODEL_CREDIT).format(
            title=_link(credit["title"], credit["source_url"]),
            author=_link(credit["author"], credit["author_url"]),
            site=escape(credit["site"]),
            license=_link(credit["license"], credit["license_url"]),
            modified=escape(credit["modified"]),
        )
        paragraphs.append(f"      <p>{text}</p>")
    return "\n".join(paragraphs)


def _library_rows() -> str:
    rows = []
    for index, (library, license_name, notice) in enumerate(
        ABOUT_DIALOG_ITEMS_THIRD_PARTY_LIBRARIES
    ):
        row_class = ' class="alt"' if index % 2 else ""
        rows.append(
            f"        <tr{row_class}>\n"
            f"          <td>{escape(library)}</td>\n"
            f"          <td>{escape(license_name)}</td>\n"
            f"          <td>{escape(notice)}</td>\n"
            "        </tr>"
        )
    return "\n".join(rows)


def about_html(creator_name: str) -> str:
    creator = escape(creator_name)
    replacements = {
        "app_name": escape(MAIN_WINDOW_TITLE),
        "version": escape(
            ABOUT_DIALOG_LABEL_VERSION.format(
                version=UpdateCheckService.CURRENT_VERSION
            )
        ),
        "description": escape(ABOUT_DIALOG_LABEL_DESCRIPTION),
        "highlights_title": escape(ABOUT_DIALOG_TITLE_HIGHLIGHTS),
        "highlights": "\n".join(
            f"        <li>{escape(item)}</li>" for item in ABOUT_DIALOG_ITEMS_HIGHLIGHTS
        ),
        "credits_title": escape(ABOUT_DIALOG_TITLE_CREDITS),
        "created_by": escape(ABOUT_DIALOG_LABEL_CREATED_BY).format(creator=creator),
        "copyright": escape(ABOUT_DIALOG_LABEL_COPYRIGHT).format(
            year=datetime.now().year,
            creator=creator,
            license=_link(ABOUT_DIALOG_LABEL_ELASTIC_LICENSE, _ELASTIC_LICENSE_URL),
        ),
        "libraries_title": escape(ABOUT_DIALOG_TITLE_THIRD_PARTY_LIBRARIES),
        "library_header": escape(ABOUT_DIALOG_HEADER_LIBRARY),
        "license_header": escape(ABOUT_DIALOG_HEADER_LICENSE),
        "notice_header": escape(ABOUT_DIALOG_HEADER_AUTHOR_NOTICE),
        "libraries": _library_rows(),
        "models_title": escape(ABOUT_DIALOG_TITLE_3D_MODELS),
        "models": model_credits_html(),
    }
    html = _ABOUT_HTML_TEMPLATE
    for key, value in replacements.items():
        html = html.replace("{{" + key + "}}", value)
    return html


class AboutDialog(QtWidgets.QDialog):
    def __init__(
        self,
        icon_provider: IWindowIconProvider,
        parent=None,
        creator_name: str = ABOUT_DIALOG_LABEL_CREATOR,
    ):
        super().__init__(parent)
        self.icon_provider = icon_provider
        self.creator_name = creator_name
        self._setup_ui()

    def _setup_ui(self) -> None:
        self.setWindowTitle(ABOUT_DIALOG_TITLE_ABOUT_OST_VISUALIZER)
        self.setModal(True)
        remove_minimize_maximize(self)
        self.icon_provider.set_window_icon(self)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(*RELAXED_MARGINS)
        layout.setSpacing(RELAXED_SPACING)
        intro = QtWidgets.QLabel(
            ABOUT_DIALOG_LABEL_LEARN_MORE_ABOUT_OST_VISUALIZER, self
        )
        intro.setFont(get_dialog_header_font())
        layout.addWidget(intro)
        self.content_view = QtWidgets.QTextBrowser(self)
        self.content_view.setReadOnly(True)
        self.content_view.setOpenExternalLinks(True)
        self.content_view.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.content_view.setHtml(self._load_html_content())
        layout.addWidget(self.content_view, stretch=1)
        self.close_button = QtWidgets.QPushButton(ABOUT_DIALOG_BUTTON_CLOSE, self)
        self.close_button.setMinimumWidth(DIALOG_BUTTON_WIDTH)
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(
            self.close_button, alignment=QtCore.Qt.AlignmentFlag.AlignRight
        )
        self.setFixedSize(ABOUT_WINDOW_WIDTH, ABOUT_WINDOW_HEIGHT)

    def _load_html_content(self) -> str:
        return about_html(self.creator_name)

    def cleanup(self) -> None:
        if self.close_button:
            try:
                self.close_button.clicked.disconnect()
            except (TypeError, RuntimeError):
                pass
            self.close_button = None
        if self.content_view:
            self.content_view.clear()
            self.content_view = None
        self.creator_name = None
        self.icon_provider = None

    def closeEvent(self, event) -> None:
        self.cleanup()
        event.accept()
