"""What a person types to search never travels in an address: the access logs keep the query
string (design/08-security-privacy.md). A search is a POST with the words in the body."""

from __future__ import annotations


def test_no_search_takes_its_words_in_the_address():
    from app.main import app

    searches = {
        f"{method.upper()} {path}"
        for path, operations in app.openapi()["paths"].items()
        for method, operation in operations.items()
        for p in operation.get("parameters", [])
        if p["in"] == "query" and p["name"] == "q"
    }
    assert searches == set()
    assert set(app.openapi()["paths"]["/v1/geocode"]) == {"post"}
