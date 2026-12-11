# Antigravity Skills

A collection of custom agent skills for Google Antigravity.

## Skills

| Skill | Description |
|---|---|
| [`booklet-toc`](./booklet-toc) | Create, clean, or complete a print-book-grade, numbered Table of Contents (with clickable links, PDF bookmarks, and Roman-numeral front-matter numbering) for both 2-up booklet-imposed PDFs and standard 1-up PDF books. Includes multi-core parallel batch processing and an automated per-book QA auditor. |

## Installation

Clone this repository and copy any skill folder into your Antigravity skills directory:

### Windows (PowerShell)
```powershell
git clone https://github.com/happinessisreal/antigravity-skills.git
Copy-Item -Recurse ".\antigravity-skills\booklet-toc" "$HOME\.gemini\config\skills\booklet-toc"
```

### macOS / Linux
```bash
git clone https://github.com/happinessisreal/antigravity-skills.git
cp -r ./antigravity-skills/booklet-toc ~/.gemini/config/skills/booklet-toc
```

### Dependencies (for `booklet-toc`)
```powershell
py -m pip install pymupdf
```

Once installed, invoke the skill in Antigravity with `/booklet-toc`.
