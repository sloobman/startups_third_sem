"""Compare OpenAPI with live FastAPI handlers in an isolated, temporary SQLite database.
Run with Python 3.12. Add --export to write the specification and test record.
"""
import argparse
import json
import os
import secrets
import sys
import tempfile
from datetime import datetime
from pathlib import Path

VERIFICATION = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VERIFICATION.parent))


def exercise(temp):
    os.environ["HOLDIT_DATABASE_URL"] = "sqlite:///" + (Path(temp) / "contract.db").as_posix()
    os.environ["HOLDIT_JWT_SECRET"] = secrets.token_urlsafe(32)
    from fastapi.testclient import TestClient
    from api_fastapi.app.main import app
    from api_fastapi.app.db import engine

    observations = []
    try:
        with TestClient(app) as client:
            schema = client.get("/openapi.json").json()

            def request(verb, route, expected, headers=None, body=None, article_id=None):
                path = route.format(article_id=article_id)
                response = client.request(verb, path, headers=headers, json=body)
                codes = schema["paths"][route][verb.lower()]["responses"]
                if response.status_code != expected or str(expected) not in codes:
                    raise ValueError((route, expected, response.status_code, list(codes)))
                payload = response.json()
                if expected == 201 and route in (articles, highlights):
                    reference = codes["201"]["content"]["application/json"]["schema"]["$ref"]
                    expected_model = "ArticleOut" if route == articles else "HighlightOut"
                    if reference != "#/components/schemas/" + expected_model:
                        raise ValueError(reference)
                row = dict(method=verb, path=path, expected=expected, actual=response.status_code)
                if route in (articles, highlights) and "id" in payload:
                    row["id"] = payload["id"]
                observations.append(row)
                return payload

            articles = "/api/articles"
            card = articles + "/{article_id}"
            highlights = card + "/highlights"
            auth = "/api/auth/"
            user = dict(email="owner@example.org", password=secrets.token_urlsafe(20))
            other = dict(email="other@example.org", password=secrets.token_urlsafe(20))
            request("POST", auth+"register", 201, body=user)
            request("POST", auth+"register", 409, body=user)
            request("POST", auth+"login", 401, body=other)
            def login(account):
                token = request("POST", auth+"login", 200, body=account)["token"]
                return {"Authorization": "Bearer " + token}
            one = login(user)
            request("POST", auth+"register", 201, body=other)
            two = login(other)
            request("GET", auth+"me", 401)
            request("GET", auth+"me", 200, one)
            request("GET", articles, 401)
            request("GET", articles, 200, one)
            a = dict(client_id="sample", url="https://example.org/article", title="Тест", content="Текст статьи.")
            q = dict(client_id="sample-h", quote="Текст")
            request("POST", articles, 401, body=a)
            request("POST", articles, 422, one, {})
            first = request("POST", articles, 201, one, a)["id"]
            again = request("POST", articles, 200, one, a)["id"]
            if first != again:
                raise ValueError("article ID changed")
            for verb, route, body in [("GET",card,None),("PATCH",card,{"title":"Новое название"}),
                                       ("POST",highlights,q),("DELETE",card,None)]:
                request(verb, route, 401, None, body, first)
                request(verb, route, 404, two, body, first)
            request("GET",card,200,one,None,first)
            request("PATCH",card,200,one,{"title":"Новая версия"},first)
            request("POST",highlights,422,one,{},first)
            created = request("POST",highlights,201,one,q,first)
            repeat = request("POST",highlights,200,one,q,first)
            if created["id"] != repeat["id"]:
                raise ValueError("highlight ID changed")
            saved = request("GET",card,200,one,None,first)
            if saved["title"] != "Новая версия" or saved["highlights_count"] != 1:
                raise ValueError("article mismatch")
            request("DELETE",card,200,one,None,first)
            request("GET",card,404,one,None,first)
    finally:
        engine.dispose()
    return schema, observations


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        spec, rows = exercise(temp)
    spec_path = VERIFICATION/"design"/"openapi.json"
    if args.export:
        protocol = dict(date=datetime.now().astimezone().isoformat(), api="FastAPI",
                        db="SQLite", client="TestClient", requests=len(rows), observations=rows)
        for out, obj in [(spec_path,spec), (VERIFICATION/"results"/"contract.json",protocol)]:
            out.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n", encoding="utf-8")
    elif json.loads(spec_path.read_text(encoding="utf-8")) != spec:
        raise ValueError("Packaged OpenAPI differs from /openapi.json")
    print(f"OpenAPI matches {len(rows)} responses. Repeated IDs and card contents verified.")
