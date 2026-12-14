from ...interfaces.i_mdb_writer import IMdbWriter


class SaveAnnotationTextPropertiesUseCase:
    def __init__(self, mdb_writer: IMdbWriter) -> None:
        self._writer = mdb_writer

    def execute(
        self, db_path: str, updates: list[tuple[str, str, dict[str, object]]]
    ) -> bool:
        return self._writer.save_annotation_text_properties(db_path, updates)
