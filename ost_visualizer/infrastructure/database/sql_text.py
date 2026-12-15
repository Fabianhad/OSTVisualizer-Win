from ..errors import unsafe_sql_identifier


def bracketed(name: str) -> str:
    if not name or "]" in name or not name.isprintable():
        raise unsafe_sql_identifier(name)
    return f"[{name}]"
