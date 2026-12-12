"""Local CodeGraph for Python symbols, SQL tables and web components. No disk cache."""

import argparse
import ast
import re
from collections import defaultdict
from pathlib import Path

root = Path(__file__).resolve().parents[1]


def symbols(path):
    source = path.read_text("utf8")
    if path.suffix == ".py":
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                yield node.name, node.lineno
    else:
        for i, line in enumerate(source.splitlines(), 1):
            for name in re.findall(r"(?:function|type|interface|CREATE TABLE)\s+([\w.]+)", line):
                yield name, i


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("symbol", nargs="?", default="")
    query = parser.parse_args().symbol.casefold()
    definitions = defaultdict(list)
    uses = defaultdict(set)
    for folder in ["wardata", "tests", "migrations", "web/src", "docs/ui"]:
        for path in sorted((root / folder).rglob("*")):
            if path.suffix not in {
                ".sql",
                ".ts",
                ".tsx",
                ".py",
                ".js",
            } or not path.resolve().is_relative_to(root):
                continue
            name = path.relative_to(root).as_posix()
            for symbol, line in symbols(path):
                definitions[symbol].append(f"{name}:{line}")
            for ref in re.findall(r"\b\w+\b", path.read_text("utf8")):
                uses[ref].add(name)
    for symbol in sorted(definitions):
        if query in symbol.casefold():
            print(symbol, *definitions[symbol], "<-", *sorted(uses[symbol]))


if __name__ == "__main__":
    main()
