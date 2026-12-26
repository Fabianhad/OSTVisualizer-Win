class DamagedFileNotCopiedError(OSError):
    def __init__(self, message: str, readable: object) -> None:
        super().__init__(message)
        self.readable = readable
