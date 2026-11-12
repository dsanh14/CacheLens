"""Render Contract-3 analysis as a self-contained, offline HTML report."""

from jinja2 import Environment, PackageLoader, StrictUndefined

from cachelens.result import AnalysisResult

_ENV = Environment(
    loader=PackageLoader("cachelens", "templates"),
    autoescape=True,
    undefined=StrictUndefined,
)
_ENV.filters["thousands"] = "{:,}".format


def render_report(result: AnalysisResult) -> str:
    """Display supplied results without recomputing analysis or calling an engine."""
    return _ENV.get_template("report.html").render(result=result)
