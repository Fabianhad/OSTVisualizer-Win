from dataclasses import dataclass, field


@dataclass
class WriteReloadResult:
    value: object = None
    write_success: bool = False
    reload_success: bool = False
    failure_reason: str | None = None
    blocked_uids: list[str] = field(default_factory=list)
    user_message: str = field(default="", repr=False)
    notes_left_out: int = field(default=0, repr=False)

    @property
    def success(self) -> bool:
        return (
            self.write_success
            and self.reload_success
            and not self.failure_reason
            and not self.blocked_uids
        )

    @property
    def refresh_failed(self) -> bool:
        return self.write_success and not self.reload_success

    def __bool__(self) -> bool:
        return self.success
