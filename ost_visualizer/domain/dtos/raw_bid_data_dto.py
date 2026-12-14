from dataclasses import dataclass, field

RawRow = dict[str, str]
RawTable = list[RawRow]


@dataclass
class RawBidData:
    bid_row: RawRow = field(default_factory=dict)
    bid_tables: dict[str, RawTable] = field(default_factory=dict)
    page_tables: dict[str, RawTable] = field(default_factory=dict)
    global_tables: dict[str, RawTable] = field(default_factory=dict)
