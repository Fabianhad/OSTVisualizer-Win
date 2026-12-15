import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
    parse_xml_text,
)
from tests.helpers.hostile_xml import hostile_documents

_ALL_NODES = {"insert_comments": True, "insert_pis": True}

_DOCUMENTS = (
    (
        (
            '<?xml version="1.0" encoding="utf-8"?><Legends dX="1" dY="2"><!-- note -->'
            '<Legend dX="3"/><?pi keep?></Legends>'
        ),
        b'<Legends dX="1" dY="2"><Legend dX="3" /></Legends>',
        b'<Legends dX="1" dY="2"><!-- note --><Legend dX="3" /><?pi keep?></Legends>',
    ),
    (
        (
            '<Bid UID="1" Name="café &amp; bar">text<BidPage UID="2">&lt;tag&gt;'
            "</BidPage>tail</Bid>"
        ),
        (
            b'<Bid UID="1" Name="caf&#233; &amp; bar">text<BidPage UID="2">'
            b"&lt;tag&gt;</BidPage>tail</Bid>"
        ),
        (
            b'<Bid UID="1" Name="caf&#233; &amp; bar">text<BidPage UID="2">'
            b"&lt;tag&gt;</BidPage>tail</Bid>"
        ),
    ),
    (
        '<x:Root xmlns:x="urn:example"><x:Item a="1"/></x:Root>',
        b'<ns0:Root xmlns:ns0="urn:example"><ns0:Item a="1" /></ns0:Root>',
        b'<ns0:Root xmlns:ns0="urn:example"><ns0:Item a="1" /></ns0:Root>',
    ),
    (
        '<XML_ROOT>\n  <Bid UID="1"/>\n</XML_ROOT>',
        b'<XML_ROOT>\n  <Bid UID="1" />\n</XML_ROOT>',
        b'<XML_ROOT>\n  <Bid UID="1" />\n</XML_ROOT>',
    ),
)

_MALFORMED = (
    ("<Bid>", "no element found: line 1, column 5"),
    ("<Bid></Other>", "mismatched tag: line 1, column 7"),
    ("", "no element found: line 1, column 0"),
    ("text", "syntax error: line 1, column 0"),
)


class XmlDocumentParsingTests(unittest.TestCase):
    def test_text_gives_the_element_tree_result_with_and_without_comments(self):
        for document, plain, with_all_nodes in _DOCUMENTS:
            for value in (document, document.encode("utf-8")):
                with self.subTest(document=document, kind=type(value).__name__):
                    self.assertEqual(ET.tostring(parse_xml_text(value)), plain)
                    self.assertEqual(
                        ET.tostring(parse_xml_text(value, **_ALL_NODES)),
                        with_all_nodes,
                    )

    def test_a_file_gives_the_element_tree_result_without_comments(self):
        with tempfile.TemporaryDirectory() as temp:
            for index, (document, plain, _with_all_nodes) in enumerate(_DOCUMENTS):
                path = Path(temp) / f"document_{index}.ost"
                path.write_text(document, encoding="utf-8")
                for source in (path, str(path)):
                    with self.subTest(index=index, source=type(source).__name__):
                        tree = parse_xml_file(source)
                        self.assertIsInstance(tree, ET.ElementTree)
                        self.assertEqual(ET.tostring(tree.getroot()), plain)

    def test_malformed_xml_raises_the_expat_parse_error(self):
        for document, message in _MALFORMED:
            with self.subTest(document=document):
                with self.assertRaises(ET.ParseError) as raised:
                    parse_xml_text(document)
                self.assertEqual(str(raised.exception), message)


class XmlDocumentRefusalTests(unittest.TestCase):
    def test_every_hostile_document_is_refused_at_its_doctype(self):
        for label, document in hostile_documents("Bid").items():
            for options in ({}, _ALL_NODES):
                with self.subTest(label=label, options=options):
                    with self.assertRaises(ET.ParseError) as raised:
                        parse_xml_text(document, **options)
                    self.assertEqual(
                        str(raised.exception), "XML with a DOCTYPE is refused: Bid"
                    )

    def test_a_hostile_file_is_refused_before_any_entity_is_read(self):
        with tempfile.TemporaryDirectory() as temp:
            for label, document in hostile_documents("XML_ROOT").items():
                path = Path(temp) / "hostile.ost"
                path.write_text(document, encoding="utf-8")
                with (
                    self.subTest(label=label),
                    self.assertRaises(ET.ParseError) as raised,
                ):
                    parse_xml_file(path)
                self.assertEqual(
                    str(raised.exception), "XML with a DOCTYPE is refused: XML_ROOT"
                )


if __name__ == "__main__":
    unittest.main()
