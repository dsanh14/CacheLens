# Reporting workflow v1 — Nov 9, 2026

Reusable codification of the CAC21/25/30 session, not a verbatim historical prompt.

Implement the requested report ticket from existing AnalysisResult 0.3.0 data.
Use writing-plans → inline executing-plans → GOAT review until material findings
are resolved. Keep plans local/uncommitted and changes concise; delegated routine
approval does not record the teammate's contract sign-off or merge approval.

Use existing Jinja2 to emit a self-contained offline HTML file. Autoescape every
input string; never treat prompt excerpts/diffs/URLs as trusted markup. Preserve
source provenance per statistics block and label projections/estimates honestly.
Show null/empty states and zero indices/costs explicitly. Protect input/existing
files, validate before output, and test actual error paths without network/model
calls. Every new test starts with an intent comment and proves a distinct behavior.

Keep one ticket per branch/PR, stacked in dependency order. Verify each branch's
full suite and actual installed-wheel rendering. Inspect browser screenshots at
an explicitly set viewport: browser window size alone may yield a cropped mobile
capture. Retain the mock and factual course evidence; do not invent tool use or
numeric results before running the command that produces them.
