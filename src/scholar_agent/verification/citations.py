"""Cross-check \\cite keys in LaTeX against a .bib file. Offline: no lookups."""

import re
from pathlib import Path

# \cite, \citep, \citet*, \parencite, \textcite, \autocite, \footcite, \nocite ... with optional [..][..]
CITE = re.compile(r"\\[a-zA-Z]*cite[a-zA-Z]*\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
COMMENT = re.compile(r"(?<!\\)%.*")


def tex_files(path: str | Path) -> list[Path]:
    """One .tex file, or every .tex file under a folder (multi-file papers, supplements)."""
    p = Path(path).expanduser()
    return sorted(p.rglob("*.tex")) if p.is_dir() else [p]


def cited_keys(paths: list[Path]) -> dict[str, list[str]]:
    """{key: ['file.tex:line', ...]} for every key cited in the files."""
    found: dict[str, list[str]] = {}
    for f in paths:
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for m in CITE.finditer(COMMENT.sub("", line)):
                for key in filter(None, (k.strip() for k in m[1].split(","))):
                    found.setdefault(key, []).append(f"{f.name}:{n}")
    return found


def check_citations(bib_keys: list[str], tex_path: str | Path) -> dict:
    """missing: cited but not in the .bib (LaTeX prints '?'); unused: in the .bib but never cited."""
    cited = cited_keys(tex_files(tex_path))
    keys = set(bib_keys)
    missing = {k: where for k, where in cited.items() if k not in keys and k != "*"}
    unused = [] if "*" in cited else sorted(keys - set(cited))  # \nocite{*} uses every entry
    case = {k: next(b for b in keys if b.lower() == k.lower()) for k in missing
            if any(b.lower() == k.lower() for b in keys)}
    return {"tex_files": [str(p) for p in tex_files(tex_path)], "cited": len(cited),
            "missing": missing, "missing_case_only": case, "unused": unused}
