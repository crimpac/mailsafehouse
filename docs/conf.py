"""Sphinx configuration for the Mail Safehouse documentation.

Docs are written in Markdown (MyST). The API reference is generated from
Python docstrings (Google style) by sphinx-autoapi, so code documentation and
published documentation come from the same source.
"""

from __future__ import annotations

from pathlib import Path

project = "Mail Safehouse"
author = "Crimson Pacific Networks"
copyright = "2026, Crimson Pacific Networks"  # noqa: A001 - Sphinx setting name

extensions = [
    "myst_parser",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinxcontrib.mermaid",
    "sphinx_copybutton",
    "sphinx_design",
]

source_suffix = {".md": "markdown", ".rst": "restructuredtext"}
root_doc = "index"
# _generated holds fragments included by other pages (scripts/third_party.py).
exclude_patterns = ["_build", "_generated", "Thumbs.db", ".DS_Store"]

myst_enable_extensions = ["colon_fence", "deflist", "fieldlist", "tasklist"]
myst_fence_as_directive = ["mermaid"]
myst_heading_anchors = 3

# --- API reference from source docstrings -----------------------------------
# The backend package will live in ../backend/src. Until it exists, autoapi is
# not loaded, because it refuses to run without a source directory.
_backend_src = Path(__file__).parent.parent / "backend" / "src"
if _backend_src.exists():
    extensions.append("autoapi.extension")
autoapi_dirs = [str(_backend_src)]
autoapi_root = "reference/api"
autoapi_add_toctree_entry = True
autoapi_options = [
    "members",
    "undoc-members",
    "show-inheritance",
    "show-module-summary",
    "imported-members",
]
napoleon_google_docstring = True
napoleon_numpy_docstring = False
napoleon_use_ivar = True  # avoid duplicate attribute entries with autoapi
# Type names such as `bytes` or `Folders` exist in several modules; an
# ambiguous link in the generated reference is not worth failing the build.
suppress_warnings = ["ref.python"]

# --- HTML output -----------------------------------------------------------
html_theme = "furo"
html_title = "Mail Safehouse (beta)"
html_static_path = ["_static"]
html_css_files = ["custom.css"]
html_baseurl = "https://mailsafehouse.com/"
# The installer, served as https://mailsafehouse.com/install.sh.
html_extra_path = ["../install.sh"]
