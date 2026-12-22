import json
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from lxml import etree, html

from selector_health import (
    InvalidSelector,
    LimitExceeded,
    Selector,
    SelectorReport,
    evaluate,
)

EXAMPLE = {"a": "<h1>A</h1>", "b": "<h1> </h1><h1>B</h1>", "c": "<p>x</p>"}


def stats(docs: Any, selector: str | Selector, **kwargs: Any) -> Any:
    return evaluate(docs, {"s": selector}, **kwargs).selectors["s"]


def test_ac01_example() -> None:
    report = evaluate(EXAMPLE, {"title": "h1"})
    s = report.selectors["title"]
    assert (report.documents, report.evaluated) == (3, 3)
    assert (s.matched_documents, s.match_rate, s.total_nodes) == (2, 2 / 3, 3)
    assert s.cardinality == {"0": 1, "1": 1, "2-5": 1, "6+": 0}
    assert (s.empty_values, s.empty_rate, s.documents_all_empty) == (1, 1 / 3, 0)
    assert s.examples == {"missing": ("c",), "multiple": ("b",), "empty": ("b",)}
    data = json.loads(report.to_json())
    assert list(report.to_dict())[:2] == ["schema_version", "tool"]
    assert data == report.to_dict()


def test_ac02_css_xpath_and_attributes() -> None:
    docs = {
        "a": '<div class="p"><a href="/1">one</a><a href="">two</a><a>three</a></div>',
        "b": '<a href="  ">x</a>',
    }
    assert stats(docs, "div.p a") == stats(
        docs,
        Selector("//div[contains(concat(' ', normalize-space(@class), ' '), ' p ')]//a", "xpath"),
    )
    by_attr = stats(docs, Selector("a", extract="attr:href"))
    assert (by_attr.total_nodes, by_attr.empty_values, by_attr.documents_all_empty) == (4, 3, 1)
    strings = stats(docs, Selector("//a/@href", "xpath"))
    assert (strings.total_nodes, strings.empty_values) == (3, 2)
    for mode in ("html", "attr:nope"):
        assert stats(docs, Selector("//a/@href", "xpath", mode)) == strings
    assert stats(docs, Selector("//a/text()", "xpath")).empty_values == 0


def test_ac03_unclosed_empty_and_meta_charset() -> None:
    latin = '<meta charset="iso-8859-1"><p>é</p>'.encode("latin-1")
    utf = '<meta charset="utf-8"><p>é</p>'.encode()
    docs: dict[str, str | bytes] = {
        "unclosed": "<div><p>one<p>two",
        "empty": "",
        "blank": b" \n\t ",
        "comment": "<!-- only -->",
        "doctype": "<!DOCTYPE html>",
        "latin": latin,
        "utf": utf,
        "declared-str": '<?xml version="1.0" encoding="latin-1"?><p>é</p>',
    }
    report = evaluate(docs, {"p": "p", "accent": Selector("//p[.='é']", "xpath")}, max_examples=10)
    assert report.unparseable == ("empty", "blank", "comment", "doctype")
    assert report.evaluated == 4
    assert report.selectors["p"].total_nodes == 5
    assert report.selectors["accent"].total_nodes == 3


@pytest.mark.parametrize(
    "selector",
    [
        "",
        "a::text",
        ":bogus",
        "a[",
        Selector("//a[", "xpath"),
        Selector("foo()", "xpath"),
        Selector("//x:a", "xpath"),
        Selector("$v", "xpath"),
        Selector("count(//a)", "xpath"),
        Selector("string(//a)", "xpath"),
        Selector("boolean(//a)", "xpath"),
        Selector("//namespace::*", "xpath"),
    ],
)
def test_ac04_invalid_selectors(selector: str | Selector) -> None:
    consumed: list[int] = []

    def docs() -> Iterator[tuple[str, str]]:
        consumed.append(1)
        yield "a", "<a></a>"

    with pytest.raises(InvalidSelector, match="'broken'") as info:
        evaluate(docs(), {"ok": "a", "broken": selector})
    assert isinstance(info.value, ValueError)
    assert info.value.__cause__ is None
    assert not consumed


def test_ac04_error_only_reachable_on_real_document() -> None:
    with pytest.raises(InvalidSelector, match="'s'"):
        evaluate({"a": "<p></p>"}, {"s": Selector("//p[secretfn()]", "xpath")})


def test_ac05_no_external_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # libxml2 asks a parser's resolvers before loading any external resource.
    requested: list[str] = []

    class Recorder(etree.Resolver):
        def resolve(self, url: str, pubid: str, context: Any) -> None:
            requested.append(url)

    original = html.HTMLParser

    def recording_parser(**kwargs: Any) -> html.HTMLParser:
        parser = original(**kwargs)
        parser.resolvers.add(Recorder())
        return parser

    monkeypatch.setattr(html, "HTMLParser", recording_parser)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET")
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.setblocking(False)
        url = f"http://127.0.0.1:{server.getsockname()[1]}/x"
        for target in (secret.as_uri(), url):
            doc = (
                f'<!DOCTYPE html SYSTEM "{target}" [<!ENTITY e SYSTEM "{target}">]>'
                f'<html><head><link rel="stylesheet" href="{target}"></head>'
                f'<body><p>&e;</p><img src="{target}">'
                f'<iframe src="{target}"></iframe></body></html>'
            )
            report = evaluate(
                {"str": doc, "bytes": doc.encode()},
                {
                    "leak": Selector("//*[contains(., 'TOPSECRET')]", "xpath"),
                    # Some libxml2 versions add a <p> for the leftover "]>" of the doctype.
                    "entity": Selector("//p[.='&e;']", "xpath"),
                },
            )
            assert report.evaluated == 2
            assert report.selectors["leak"].total_nodes == 0
            assert report.selectors["entity"].total_nodes == 2
        assert requested == []
        # Positive control: the hook does see a parser that loads external resources.
        control = etree.XMLParser(load_dtd=True, no_network=True)
        control.resolvers.add(Recorder())
        with pytest.raises(etree.XMLSyntaxError):
            etree.fromstring(f'<!DOCTYPE a SYSTEM "{secret.as_uri()}"><a>', control)
        assert requested
        with pytest.raises(BlockingIOError):
            server.accept()


def test_ac06_all_unparseable_gives_none_ratios() -> None:
    report = evaluate({"a": "", "b": b""}, {"s": "p"})
    s = report.selectors["s"]
    assert (report.evaluated, s.match_rate, s.empty_rate) == (0, None, None)
    assert json.loads(report.to_json())["selectors"]["s"]["match_rate"] is None


def test_ac06_empty_input() -> None:
    for docs in ({}, []):
        report = evaluate(docs, {"s": "p"})
        assert report.documents == 0
        assert report.selectors["s"].match_rate is None


def test_ac06_limits() -> None:
    docs = [("a", "<p/>"), ("b", "<p/>")]
    assert evaluate(docs, {"s": "p"}, max_documents=2).documents == 2
    with pytest.raises(LimitExceeded):
        evaluate(docs, {"s": "p"}, max_documents=1)
    with pytest.raises(LimitExceeded):
        evaluate(dict(docs), {"s": "p"}, max_documents=0)
    report = evaluate(
        {"fits": "<p>é</p>", "str": "<p>éé</p>", "bytes": b"<p>abcd</p>", "long": "x" * 50},
        {"s": "p"},
        max_document_bytes=9,
    )
    assert report.oversized == ("str", "bytes", "long")
    assert report.evaluated == 1
    capped = stats({str(i): "<i></i>" for i in range(9)}, "p", max_examples=2)
    assert capped.examples["missing"] == ("0", "1")
    assert stats(EXAMPLE, "h1", max_examples=0).examples == {
        "missing": (),
        "multiple": (),
        "empty": (),
    }


@pytest.mark.parametrize(
    "content",
    [
        "<div>" * 3000 + "x" + "</div>" * 3000 + "<p>after</p>",
        "<p>" + "a" * 11_000_000 + "</p><p>after</p>",
    ],
    ids=["depth", "text-size"],
)
def test_ac06_parser_resource_limit_is_not_silent_truncation(content: str) -> None:
    report = evaluate({"a": content}, {"s": "p"}, max_document_bytes=20_000_000)
    assert report.unparseable == ("a",)
    assert report.evaluated == 0


BIG = "a" * 11_000_000


@pytest.mark.parametrize(
    "content",
    [
        f"<p>{BIG}</p><p>after</p>",
        f"<p title='{BIG}'></p><p>after</p>",
        f"<p></p><!--{BIG}--><p>after</p>",
        f"<p></p><?x {BIG}?><p>after</p>",
        f"<script>{BIG}</script><p>after</p>",
        f"<style>{BIG}</style><p>after</p>",
    ],
    ids=["text", "attribute", "comment", "pi", "script", "style"],
)
@pytest.mark.parametrize("as_bytes", [False, True], ids=["str", "bytes"])
def test_ac06_big_content_is_complete_or_unparseable(content: str, as_bytes: bool) -> None:
    # Which limits exist depends on the libxml2 version bundled with lxml.
    size = len(BIG)
    complete = (
        f"//p[.='after'] and (//*[string-length(text()) >= {size}]"
        f" or //@*[string-length() >= {size}] or //comment()[string-length() >= {size}]"
        f" or //processing-instruction()[string-length() >= {size}])"
    )
    report = evaluate(
        {"a": content.encode() if as_bytes else content},
        {"all": Selector(f"/html[{complete}]", "xpath")},
        max_document_bytes=20_000_000,
    )
    assert report.unparseable == ("a",) or report.selectors["all"].total_nodes == 1


@pytest.mark.parametrize(
    "content",
    [
        b"<p>a\xff\xfe</p>",
        b'<meta charset="utf-8"><p title="\xff">a\xc3</p><\xffx>q</\xffx><!--\xff-->',
        b'<p>\xc3\xa9\xff</p><meta charset="utf-8"><p title="\xff">\xff</p>',
        b'\xef\xbb\xbf<p title="\xff">a\xff</p>',
        b'<meta charset="utf-8"><p>\xed\xa0\x80</p>',
        '<p title="\ud800">a\udfff</p><\ud800x>q</\ud800x>',
    ],
)
def test_invalid_encoding_can_be_read_back(content: str | bytes) -> None:
    report = evaluate(
        {"a": content},
        {
            "text": "*",
            "attr": Selector("*", extract="attr:title"),
            "strings": Selector("//text() | //@* | //comment()", "xpath"),
        },
    )
    assert report.documents == 1


def test_unknown_charset_name_is_not_taken_for_a_limit() -> None:
    report = evaluate({"a": b'<meta charset="huge too long"><p>a</p>'}, {"p": "p"})
    assert report.selectors["p"].total_nodes == 1


@pytest.mark.parametrize(
    "charset", ["shift_jis", "windows-1252", "us-ascii", "euc-kr", "big5", "utf-7"]
)
def test_undecodable_bytes_are_not_silent_truncation(charset: str) -> None:
    content = f'<meta charset="{charset}"><p>a'.encode() + b"\x81\xff</p><p>after</p>"
    report = evaluate({"a": content}, {"p": "p"})
    assert report.unparseable == ("a",)


def test_truncated_utf16_is_unparseable() -> None:
    content = "<p>a".encode("utf-16") + b"\x00\xd8" + "</p><p>b</p>".encode("utf-16-le")
    assert evaluate({"a": content}, {"p": "p"}).unparseable == ("a",)


@pytest.mark.parametrize(
    "content",
    [
        "<p>日本</p><p>after</p>".encode("shift_jis").join([b'<meta charset="shift_jis">', b""]),
        "<p>é</p><p>after</p>".encode("utf-16"),
        b'<meta charset="utf-8"><p>a\xff</p><p>after</p>',
        b"\xef\xbb\xbf<p>a\xff</p><p>after</p>",
    ],
    ids=["shift_jis", "utf-16", "bad-utf-8", "bad-utf-8-bom"],
)
def test_decodable_or_replaceable_bytes_are_evaluated(content: bytes) -> None:
    report = evaluate({"a": content}, {"all": "p", "text": Selector("//p/text()", "xpath")})
    assert report.evaluated == 1
    assert report.selectors["all"].total_nodes == 2
    assert report.selectors["text"].empty_values == 0


@pytest.mark.parametrize(
    "content",
    [
        "<p>x</p></huge>",
        "<p>x</p></too-big>",
        "<huge></huge><p>x</p>",
        "<p huge=1 huge=2>x</p>",
        "<p>x</p><!-- huge, too long",
    ],
)
def test_document_names_are_not_taken_for_a_limit(content: str) -> None:
    report = evaluate({"a": content}, {"p": "p"})
    assert report.selectors["p"].total_nodes == 1


@pytest.mark.parametrize(
    "tail",
    [
        "<div>" * 3000 + "</div>" * 3000 + "<p>after</p>",
        "<p>" + "a" * 11_000_000 + "</p><p>after</p>",
    ],
    ids=["depth", "text-size"],
)
def test_ac06_limit_after_many_errors(tail: str) -> None:
    # Older libxml2 stops logging after 100 errors.
    report = evaluate(
        {"a": "</b>" * 500 + tail},
        {"after": Selector("//p[.='after']", "xpath")},
        max_document_bytes=20_000_000,
    )
    assert report.unparseable == ("a",) or report.selectors["after"].total_nodes == 1


def test_many_errors_alone_are_not_a_limit() -> None:
    report = evaluate({"a": "</b>" * 500 + "<p>x</p>"}, {"p": "p"})
    assert report.selectors["p"].total_nodes == 1


@pytest.mark.parametrize("expr", ["div " * 5000 + "p", "p" + ".a" * 100_000])
def test_ac04_too_complex_css(expr: str) -> None:
    with pytest.raises(InvalidSelector, match="'s'"):
        evaluate({}, {"s": expr})


def test_ac06_duplicate_ids() -> None:
    with pytest.raises(ValueError, match="duplicate") as info:
        evaluate([("private-id", "<p/>"), ("private-id", "")], {"s": "p"})
    assert "private-id" not in str(info.value)


def test_ac06_determinism_and_input_order() -> None:
    selectors = {"b": "p", "a": "h1"}
    before = dict(EXAMPLE)
    first = evaluate(EXAMPLE, selectors).to_json()
    assert first == evaluate(iter(EXAMPLE.items()), dict(reversed(selectors.items()))).to_json()
    assert before == EXAMPLE
    reversed_docs = list(reversed(EXAMPLE.items()))
    assert stats(reversed_docs, "zz").examples["missing"] == ("c", "b", "a")


def test_cardinality_buckets() -> None:
    docs = {str(n): "<html><body>" + "<p>x</p>" * n for n in (0, 1, 2, 5, 6)}
    assert stats(docs, "p").cardinality == {"0": 1, "1": 1, "2-5": 2, "6+": 1}


def test_non_element_nodes() -> None:
    s = stats({"a": "<p><!-- c --><!----></p>"}, Selector("//comment()", "xpath"))
    assert (s.total_nodes, s.empty_values) == (2, 1)
    assert stats({"a": "<p><!-- c -->t</p>"}, "p").empty_values == 0
    assert stats({"a": "<p><!-- c --></p>"}, "p").empty_values == 1
    assert stats({"a": "<p></p>"}, Selector("p", extract="html")).empty_values == 0


@pytest.mark.parametrize(
    ("args", "kwargs", "error"),
    [
        (({}, {}), {}, ValueError),
        (({}, ["p"]), {}, TypeError),
        (({}, {1: "p"}), {}, TypeError),
        (({}, {"\udcff": "p"}), {}, ValueError),
        (({}, {"s": 1}), {}, TypeError),
        (({}, {"s": "p"}), {"max_documents": -1}, ValueError),
        (({}, {"s": "p"}), {"max_examples": True}, TypeError),
        (([("a",)], {"s": "p"}), {}, TypeError),
        ((["ab"], {"s": "p"}), {}, TypeError),
        (([(1, "<p/>")], {"s": "p"}), {}, TypeError),
        (([("\udcff", "<p/>")], {"s": "p"}), {}, ValueError),
        (([("a", None)], {"s": "p"}), {}, TypeError),
    ],
)
def test_malformed_arguments(args: Any, kwargs: Any, error: type[Exception]) -> None:
    with pytest.raises(error):
        evaluate(*args, **kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "regex"},
        {"extract": "inner"},
        {"extract": "attr:"},
        {"extract": "attr:a b"},
        {"extract": "attr:{x"},
        {"extract": "attr:\x01"},
        {"extract": "attr:\uffff"},
    ],
)
def test_invalid_selector_object(kwargs: Any) -> None:
    with pytest.raises(ValueError):
        Selector("p", **kwargs)


def test_iterable_errors_propagate() -> None:
    def docs() -> Iterator[tuple[str, str]]:
        yield "a", "<p/>"
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        evaluate(docs(), {"s": "p"})


def test_surrogate_in_content_and_report_type() -> None:
    report = evaluate({"a": "<p>\ud800</p>"}, {"s": "p"})
    assert isinstance(report, SelectorReport)
    assert report.selectors["s"].total_nodes == 1


def test_readme_quickstart_runs(capsys: pytest.CaptureFixture[str]) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    code = readme.split("```python\n", 1)[1].split("```", 1)[0]
    exec(compile(code, "README.md", "exec"), {})
    assert capsys.readouterr().out == "0.6666666666666666 0.3333333333333333\n('c',)\n"
