# Product PRD: slugify (smoke test)

## Goal
A small Python module that turns a title into a URL slug.

## Requirements
- PR-1: The function `slugify(title: str) -> str` is in the file `slugify.py`.
- PR-2: It makes the text lower case, replaces each run of characters that are not letters or digits with one `-`, and removes `-` at the start and the end.
- PR-3: `slugify("  Hello, World!  ")` returns `hello-world`. `slugify("")` returns an empty string.
- PR-4: A non-string input raises `TypeError`.
- PR-5: Tests are in `test_slugify.py` (pytest). They cover PR-2, PR-3 and PR-4.

## Constraints
- Python standard library only. No database. No network.
