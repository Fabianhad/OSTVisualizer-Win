from dataclasses import dataclass


@dataclass
class VersionInfo:
    current_version: str
    your_version: str
    is_newer: bool
    download_url: str = ""
    release_date: str = ""
    release_url: str = ""
    release_notes_url: str | None = None
    release_notes_markdown: str = ""
