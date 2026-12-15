from collections.abc import Mapping

from ..errors import unexpected_keyword_argument


def reject_unknown_options(
    function_name: str, options: Mapping[str, object], option_type: type
) -> None:
    allowed = option_type.__required_keys__ | option_type.__optional_keys__
    for name in options:
        if name not in allowed:
            raise unexpected_keyword_argument(function_name, name)
