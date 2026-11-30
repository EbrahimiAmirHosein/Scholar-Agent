# scholar-agent

**Find real references. Verify the ones you have. Never trust a citation an LLM typed.**

## Motivation

Building a reference list is one of the slowest, least rewarding parts of writing a paper. Researchers search databases one query at a time. They open each result, copy its citation by hand, and still miss relevant work that never showed up under the keywords they thought of.

AI assistants were supposed to help with this, but they made a different problem worse. Language models produce references that *look* right but aren't:

- papers that don't exist,
- real papers with the wrong authors, year, venue or DOI,
- DOIs that point to a different paper,
- hand-written BibTeX full of small errors that compile without complaint.

These errors are hard to spot because they're plausible. Once they reach a published manuscript they spread: other authors copy the citation, indexes pick it up, and the scholarly record gets a little noisier. Checking every entry by hand is tedious enough that it often doesn't happen.

## Purpose

scholar-agent helps researchers build bibliographies that point to **real, correctly described publications**, with much less manual work. It does two jobs.

1. **Discovery.** Give it a topic or an abstract. It searches open scholarly databases with several queries and follows the citation graph backward (what key papers cite) and forward (what cites them). It filters out off-topic results and returns papers that actually exist, each with its official BibTeX.

2. **Verification.** Give it an existing `.bib` file. It checks every entry against the DOI registry. It fixes wrong fields from the official record and flags entries it can't verify, DOIs that belong to another paper, and retracted work. It never touches your original file or your citation keys.

## The principle behind it

> The language model may decide *what to search for* and *which papers are relevant*.
> It never decides *what a reference says*.

Every title, author list, year, venue and DOI comes from an external, checkable record: Crossref, OpenAlex and Semantic Scholar. BibTeX is fetched from the DOI itself, and the code writes it to disk; the model never types it. The verification step uses no language model at all: each decision follows a written rule you can read and audit. When something can't be confirmed, the tool says so plainly. "Not found" means "not found", not "fake".

## Who it's for

- Researchers and students writing papers, theses and literature reviews.
- Anyone who has used an AI assistant for references and wants proof they're real.
- Reviewers and editors who want a quick sanity check of a submitted bibliography.

It works as a command-line tool, as a LangChain agent running on a free local model, and as an MCP server, so Claude Code, Codex and other MCP-capable assistants can use the same verified data instead of their own memory.

## Why open and free

Reference integrity is a shared good, so the tool runs entirely on free, open infrastructure: open scholarly APIs and a local LLM. No paid service sits between a researcher and a correct bibliography.

---

## How to use it

You don't need any API keys or accounts. The only thing to install is
[uv](https://docs.astral.sh/uv/getting-started/installation/):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### With Claude Code or Codex (recommended)

Connect it once:

```bash
# Claude Code
claude mcp add --scope user scholar-agent -- uvx --python 3.12 --from git+https://github.com/EbrahimiAmirHosein/Scholar-Agent scholar-mcp

# Codex
codex mcp add scholar-agent -- uvx --python 3.12 --from git+https://github.com/EbrahimiAmirHosein/Scholar-Agent scholar-mcp
```

Then open a terminal **in the folder with your paper**, start the assistant, and type your
request at its prompt. The same works in the Claude Code or Codex panel in VS Code.

```bash
cd ~/my-paper
claude          # or: codex
```

**Check a `.bib` file.** Name the file. In Claude Code you can also type `@` and pick it:

```text
Check bibl.bib and tell me which entries are wrong.
```

```text
Check bibl.bib against my paper in this folder, and save the results in /tmp/check.
```

You get a summary in the chat and two new files: `bibl.corrected.bib` (fixed entries, same
citation keys) and `bibl.report.md`. They go next to your file, or into the folder you name.
Your `bibl.bib` is never changed. Mentioning your paper also lists every `\cite` key missing
from the `.bib` and every entry you never cite.

**Or paste references** in any form, BibTeX or plain text:

```text
Check these references and give me corrected BibTeX:
@article{lecun2015, title={Deep Learning Methods}, author={LeCun, Yann}, year={2016}}
```

```text
Are these real? Give me BibTeX for each:
1. He K, Zhang X, Ren S, Sun J. Deep residual learning for image recognition. CVPR 2016.
2. Smith J. Quantum tile selection for zebrafish histology. Nature 2023.
```

**Or find new papers:**

```text
Find 10 papers since 2020 on stain normalisation for computational pathology, with BibTeX.
```

### From the command line

```bash
git clone https://github.com/EbrahimiAmirHosein/Scholar-Agent && cd Scholar-Agent
uv sync --extra agent

uv run scholar verify ~/my-paper/bibl.bib       # writes bibl.corrected.bib + a report next to it
uv run scholar verify bibl.bib --tex ~/my-paper --out-dir /tmp/check   # + cross-check \cite keys
uv run scholar cite-check bibl.bib ~/my-paper    # offline, instant: missing and unused keys only
uv run scholar find "your topic or abstract"    # writes new_references.bib
uv run scholar ask "Find 8 papers on ..."       # chat with the local agent
```

`find` and `ask` use a free local model through [Ollama](https://ollama.com). Run
`ollama pull qwen3.5:4b` once before using them. `verify` needs no model.

### What the results mean

| Status | Meaning |
| --- | --- |
| `verified` | Real paper, and your entry is correct. |
| `doi_added` | Real paper, your entry is correct, and its missing DOI was added. |
| `corrected` | Real paper, and some fields were fixed. |
| `ambiguous` | Several papers match; pick the right one. |
| `not_found` | No reliable record. Check it by hand; this doesn't prove it's fake. |
| `doi_mismatch` | Your DOI belongs to a different paper. |
| `skipped` | Software or a website: not in the DOI registry, so not checked. |
| `error` | A lookup failed (network or rate limit): not checked. Run again. |

Warnings in the report are differences the tool noticed but did **not** change: a year that
is one off, an author missing from your list, a citation key that names another author than
the entry, an unfilled `Accessed: YYYY-MM-DD`. You decide. When unsure, the tool never edits:
it marks the entry `ambiguous` and lists the candidates.

All options, settings and internals are in the [full usage guide](docs/USAGE.md).
