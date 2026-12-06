"""
The code-health package: what runs inside a repository that Lupin onboarded.

It holds the doc-lint rule modules (`code_health.doc_lint`), the cheap commit gate
(`code_health.gate`) and the hook scripts that call it (`hooks/`). The services that run on
Lupin's host, such as the duplicate check and the librarian, are not here.
"""
