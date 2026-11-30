# Request: project URLs in the package metadata

**From:** Diego (CAC-38) · **To:** Marc (owner of release and packaging config)

**What:** add a `[project.urls]` table to `pyproject.toml`, so the PyPI page for `cachelens-cli` links back to the repository:

```toml
[project.urls]
Homepage = "https://github.com/dsanh14/CacheLens"
Source = "https://github.com/dsanh14/CacheLens"
Issues = "https://github.com/dsanh14/CacheLens/issues"
Changelog = "https://github.com/dsanh14/CacheLens/releases"
```

Once the hosted sample report (CAC-37) is live, `Documentation` could point to it.

**Why:** the repository is public now, so these links work for anyone. Without them, the PyPI sidebar has no link to the source, the issue tracker or the docs. The README, which PyPI renders as the long description, now uses absolute GitHub links for the same reason: relative links don't resolve on PyPI.

**Things to know:** this changes metadata only, not the package contents or the sdist's `only-include`. Check it with `uv build` and then `twine check dist/*` or by reading `METADATA` in the wheel.
