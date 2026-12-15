import xml.etree.ElementTree as ET
from os import PathLike


def _doctype_refused(name: str) -> ET.ParseError:
    return ET.ParseError(f"XML with a DOCTYPE is refused: {name}")


class _DoctypeRefusingTreeBuilder(ET.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise _doctype_refused(name)


class _DocumentParser(ET.XMLParser):
    def __init__(self, *, insert_comments: bool = False, insert_pis: bool = False):
        super().__init__(
            target=_DoctypeRefusingTreeBuilder(
                insert_comments=insert_comments, insert_pis=insert_pis
            )
        )


def parse_xml_text(
    text: str | bytes, *, insert_comments: bool = False, insert_pis: bool = False
) -> ET.Element:
    parser = _DocumentParser(insert_comments=insert_comments, insert_pis=insert_pis)
    parser.feed(text)
    return parser.close()


def parse_xml_file(source: str | PathLike[str]) -> ET.ElementTree:
    tree = ET.ElementTree()
    tree.parse(source, parser=_DocumentParser())
    return tree
