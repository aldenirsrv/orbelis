# Orbelis website

A static, original Orbelis product landing page and documentation frontend. The
documentation build reads the existing project Markdown rather than maintaining
duplicate versions. The homepage uses HTML, CSS, SVG and a small amount of
vanilla JavaScript. There are no remote font or script dependencies.

## Local development

From the repository root, create a separate environment for documentation if
needed (the release environment may already contain the Markdown dependency):

```bash
python3 -m venv website/.venv
website/.venv/bin/python -m pip install -r website/requirements.txt
website/.venv/bin/python website/build.py
website/.venv/bin/python -m http.server 8765 --bind 127.0.0.1 --directory website/dist
```

Open http://127.0.0.1:8765/. Use the same build command after content changes.
The builder emits the homepage, documentation pages, assets and .nojekyll into
website/dist/ (ignored). The output uses relative links and supports hosting
under a GitHub Pages project subpath.

## Future publishing

After design approval, configure GitHub Pages with a dedicated GitHub Actions
workflow to build and deploy website/dist/. Keep the existing PyPI publishing
workflow independent. Do not publish the website or change PyPI metadata from
the local preview workflow.

All architecture diagrams are illustrative. The compatibility matrix distinguishes
the tested baseline from unvalidated alternative destinations. The site does not
claim enterprise adoption or production certification.
