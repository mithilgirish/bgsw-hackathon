"""Retrieval-augmented generation for the Advisor, stored in the shared LogPulse SQLite database.

Entry points: `hooks.index_after_run` (after each run), `hooks.chat_retrieval` (each chat question),
`api.router` (/api/rag/*). See README.md in this folder.
"""
