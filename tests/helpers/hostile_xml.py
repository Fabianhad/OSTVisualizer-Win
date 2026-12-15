"""XML documents that every parsing entry point must refuse."""

_EXPANSION_LEVELS = 9
_EXPANSION_FANOUT = 10


def hostile_documents(root: str) -> dict[str, str]:
    """A plain DOCTYPE, a nested entity expansion (billion laughs) and an external
    entity that names a local file, each around an empty ``root`` element."""
    entities = ['<!ENTITY e0 "lol">']
    for level in range(1, _EXPANSION_LEVELS + 1):
        body = f"&e{level - 1};" * _EXPANSION_FANOUT
        entities.append(f'<!ENTITY e{level} "{body}">')
    expansion = (
        f'<?xml version="1.0"?><!DOCTYPE {root} [{"".join(entities)}]>'
        f"<{root}>&e{_EXPANSION_LEVELS};</{root}>"
    )
    external = (
        f'<?xml version="1.0"?><!DOCTYPE {root} '
        f'[<!ENTITY secret SYSTEM "file:///C:/Windows/win.ini">]>'
        f"<{root}>&secret;</{root}>"
    )
    return {
        "plain doctype": f"<!DOCTYPE {root}><{root}/>",
        "entity expansion": expansion,
        "external entity": external,
    }
