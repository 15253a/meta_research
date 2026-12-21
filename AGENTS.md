# Meta Research repository instructions

This repository stores core source code, tests, runtime skills, and packaged frontend assets only. Do not commit spec, design, or audit documentation into this repository.

Backend runtime and tests require Linux (`fcntl`) with Python 3.11–3.13 (`uv.lock`). Frontend source lives in `web/` and builds into `src/meta_research/web_dist/`.

Before making changes, verify the checkout branch, `HEAD`, and working tree. Preserve external research data, frozen evidence, and existing uncommitted work. Source changes alone do not establish deployment or runtime acceptance.
