from ...shared.texts import NAME_CHANGED_ERROR_MESSAGE_THE_STORED_NAME_IS_NOT_THE


class NameChangedError(RuntimeError):
    def __init__(self, new_name: str, shown_name: str, stored_name: str) -> None:
        super().__init__(NAME_CHANGED_ERROR_MESSAGE_THE_STORED_NAME_IS_NOT_THE)
        self.new_name = new_name
        self.shown_name = shown_name
        self.stored_name = stored_name
