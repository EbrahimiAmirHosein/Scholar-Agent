# scholar-agent

Find **real** scholarly references and check or correct BibTeX against open scholarly
databases: [OpenAlex](https://openalex.org), [Crossref](https://www.crossref.org),
[Semantic Scholar](https://www.semanticscholar.org) and doi.org.

Language models are good at reading and bad at citing. They invent titles, mix up authors
and make up DOIs. scholar-agent keeps the model away from the facts:

- Every paper comes from a database search, never from the model's memory.
- Every BibTeX entry is downloaded from doi.org, never typed by the model.
- Checking a `.bib` file uses fixed matching rules, with no LLM at all.

**You don't need any API keys or accounts.** Every database it uses is free and open.

---

## Quick start: use it from Claude Code or Codex

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which is a single
installer, plus Claude Code or Codex. You don't need to clone or install anything else.

```bash
# install uv if you don't have it (macOS / Linux; Windows: see the uv link above)
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Claude Code**: run this once, and it works in every project:

```bash
claude mcp add --scope user scholar-agent -- uvx --python 3.12 --from git+https://github.com/EbrahimiAmirHosein/Scholar-Agent scholar-mcp
```

**Codex**: run this once:

```bash
codex mcp add scholar-agent -- uvx --python 3.12 --from git+https://github.com/EbrahimiAmirHosein/Scholar-Agent scholar-mcp
```

Then start Claude Code or Codex. The first start takes a few seconds while uv downloads the
tool. After that, just give it your references in any form:

```text
Check these references and give me corrected BibTeX:
@article{lecun2015, title={Deep Learning Methods}, author={LeCun, Yann and Bengio, Yoshua}, year={2016}}
@inproceedings{vaswani, title={Attention is all you need}, author={Vaswani, Ashish}, year={2017}}
```

```text
Are these real? Give me BibTeX for each:
1. He K, Zhang X, Ren S, Sun J. Deep residual learning for image recognition. CVPR 2016.
2. Smith J. Quantum tile selection for zebrafish histology. Nature 2023.
```

```text
Check my references.bib and tell me which entries are wrong.
```

```text
Find 10 papers since 2020 on stain normalisation for computational pathology, with BibTeX.
```

The assistant calls scholar-agent's tools, reports for each reference whether it is
`verified`, `corrected`, `ambiguous`, `not_found` or has a wrong DOI, and gives you corrected
BibTeX with your citation keys kept. Your own `.bib` file is never overwritten.

To update to the latest version later, run `uv cache clean scholar-agent`, or add `--refresh`
after `uvx` in the command above.

The rest of this README covers the other ways to use it, plus the details.

---

There are three ways to use it:

| Way | What you need | Best for |
| --- | --- | --- |
| [MCP server](#2-mcp-server-for-claude-code-codex-and-others) (`scholar-mcp`) | uv, and Claude Code, Codex or another MCP client | Checking and finding references from your coding assistant. See the quick start above. |
| [Command line](#1-command-line-scholar) (`scholar`) | Python. Ollama is only needed for `find` and `ask` | Checking a `.bib` file, finding papers for an abstract |
| [Local agent](#3-local-agent-scholar-ask) (`scholar ask`) | [Ollama](https://ollama.com) and a model that can call tools | A private chat assistant that runs fully on your machine |

---

## Installation (for the command line and the local agent)

You need Python 3.11 or newer. [uv](https://docs.astral.sh/uv/) is recommended.

```bash
git clone <this repository> scholar-agent
cd scholar-agent
uv sync --extra agent      # creates .venv and installs everything, including the local-LLM parts
uv sync --extra dev        # the above, plus pytest and respx to run the tests
```

You can also use pip:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[agent]"
```

The `agent` extra (LangChain, LangGraph, langchain-ollama) is only needed for `scholar ask`
and `scholar find` with query expansion. `scholar verify`, `scholar find --no-expand` and the
MCP server work without it.

This installs two commands into the environment: `scholar` (the command line) and
`scholar-mcp` (the MCP server). Run them with `uv run scholar ...`, or activate `.venv` first.

### Optional: Ollama, for `find` and `ask`

`scholar find` uses a local model to turn your text into search queries. `scholar ask` runs
a whole agent on a local model. Both need Ollama:

```bash
# install Ollama from https://ollama.com, then:
ollama pull qwen3.5:4b     # the default model; any Ollama model that supports tool calling works
```

`scholar verify` and the MCP server do **not** need Ollama.

---

## Configuration (optional)

You don't need to configure anything; the defaults work. Every setting is an environment variable that starts with `SCHOLAR_`. You can also put them
in a `.env` file in the folder you run the command from.

```dotenv
# .env
SCHOLAR_CONTACT_EMAIL=you@university.edu   # recommended, see below
SCHOLAR_OPENALEX_API_KEY=                  # optional
SCHOLAR_S2_API_KEY=                        # optional, gives higher Semantic Scholar rate limits
SCHOLAR_OLLAMA_MODEL=qwen3.5:4b
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `SCHOLAR_CONTACT_EMAIL` | `anonymous@example.com` | Sent to OpenAlex and Crossref as `mailto`. With a real address you get their faster "polite" pool. |
| `SCHOLAR_OPENALEX_API_KEY` | none | OpenAlex API key, if you have one. |
| `SCHOLAR_S2_API_KEY` | none | Semantic Scholar API key. Without it, Semantic Scholar may rate-limit you. Searches still work, because Semantic Scholar is only a bonus source. |
| `SCHOLAR_OLLAMA_MODEL` | `qwen3.5:4b` | Ollama model used by `find` and `ask`. |
| `SCHOLAR_OLLAMA_BASE_URL` | `http://localhost:11434` | Where Ollama is running. |
| `SCHOLAR_OLLAMA_NUM_CTX` | `16384` | Context window in tokens. Raise it if the agent forgets earlier tool results. Lower it if you run out of memory. |
| `SCHOLAR_AGENT_BIB_PATH` | `agent_references.bib` | Where `scholar ask` saves BibTeX. The path is relative to the folder you run it from. |
| `SCHOLAR_CACHE_PATH` | `~/.cache/scholar-agent/http_cache.sqlite` | Cache of API responses. |
| `SCHOLAR_CACHE_TTL_DAYS` | `30` | How long cached responses are reused. |
| `SCHOLAR_HTTP_TIMEOUT` | `30` | Seconds per HTTP request. |
| `SCHOLAR_MAX_RETRIES` | `4` | Retries on network errors, HTTP 429 and 5xx, with exponential backoff. |
| `SCHOLAR_TITLE_MATCH_STRONG` | `92` | Match score (0–100) needed to accept a paper as the same one. |
| `SCHOLAR_TITLE_MATCH_WEAK` | `80` | Below this score an entry is reported as `not_found`. |

Responses are cached, so running the same command twice is fast and does not query the APIs
again. To force fresh data, delete the cache file.

---

## 1. Command line (`scholar`)

### `scholar verify`: check a `.bib` file

No LLM is used. Every decision is a rule you can read in
[verifier.py](../src/scholar_agent/verification/verifier.py).

```bash
uv run scholar verify references.bib
uv run scholar verify references.bib --out-dir checked/   # keep your repository clean
uv run scholar verify references.bib --tex paper/          # also cross-check \cite keys
uv run scholar cite-check references.bib paper/            # only the \cite check: offline, instant
```

`--tex` takes one `.tex` file or a folder; every `.tex` file under the folder is read, so
supplements and `\input` files are included. The report then lists cited keys that are
**missing** from the `.bib` (LaTeX would print `?`), with a hint when only the case differs,
and entries that are **never cited**. `\nocite{*}` counts as citing everything.

It prints a table and writes three files next to your file, or into `--out-dir`:

| File | Contents |
| --- | --- |
| `references.corrected.bib` | Your file with only the wrong values edited. Everything else, including comments, `@string`s and layout, is byte-for-byte the same. |
| `references.report.md` | A summary table, every correction as old → new, the DOIs added, the entries that need your decision with their candidates, every warning, and the `\cite` cross-check |
| `references.report.json` | Full details: matched record, candidates and every field change (old and new value) |

**Your original file is never modified.** Compare the corrected copy with the original
(for example `diff references.bib references.corrected.bib`) and copy over what you accept.
A missing DOI is added as one new line right after the entry's key, so the diff stays short.

Only **content errors** are fixed:

| Field | Changed when | Left alone |
| --- | --- | --- |
| `doi` | missing | an existing DOI that points at this paper |
| `title` | the words differ | case, braces, punctuation |
| `author` | missing entirely | **never rewritten.** Missing or extra people, or a list that looks truncated (1 of 12 authors), give a **warning**. Your accents, LaTeX, `Jr` and order are kept. |
| `year` | missing, or 2+ years off (DOI path only) | 1 year off: **warning** (usually the online-first year) |
| `volume`, `number` | missing or different | |
| `pages` | missing, or same first page with a different last page | `--` vs `–`; early-access pages like `1–1`; a different first page gives a **warning** |
| `journal` | missing, or a completely different journal | abbreviations, case, subtitles |
| `booktitle` | missing | every existing value |
| `publisher`, entry type | never | always |

Warnings are differences the tool **noticed but did not apply**. You decide. Unfilled
placeholders such as `Accessed: YYYY-MM-DD` are also listed as warnings. Citation keys, the
order of entries, and fields it doesn't check (`note`, `url`, `keywords`, …) are never changed.

#### What each status means

| Status | Meaning | What to do |
| --- | --- | --- |
| `verified` | The paper was found and your entry is already correct. | Nothing. |
| `doi_added` | The paper was found, your entry is correct, and only its missing DOI was added. | Nothing. |
| `corrected` | The paper was found and other fields were fixed. | Review the changes in the report. |
| `ambiguous` | Several records fit equally well, or the best one is probably another version (reprint, other venue, a review of the work). | Pick from the candidates listed in `report.md`. |
| `not_found` | No reliable record in Crossref, OpenAlex or arXiv. | Check it by hand. This is **not** proof that the reference is fake: books, theses, very new and unindexed work often end up here. |
| `doi_mismatch` | The DOI in your entry belongs to a different paper. | Fix or remove the DOI. |
| `error` | A lookup failed (network error or rate limit), so the entry was **not** checked. | Run again later. |
| `skipped` | Software, a website or a dataset (`@software`, `@online`, `@manual`, or `@misc` with a URL). These aren't in the DOI registry, so searching would only find wrong papers. | Check the link and version yourself. |

Any matched paper that is **retracted** according to OpenAlex is flagged in its own column.

#### How an entry is checked

1. **If the entry has a DOI**, the tool looks up the DOI on Crossref. If the title matches
   (score ≥ `TITLE_MATCH_WEAK`), the entry is verified or corrected. If the title doesn't
   match, the status is `doi_mismatch`. If the DOI isn't registered, the next steps run.
2. **If the entry names an arXiv ID** (in `eprint`, `journal`, `url`, `note`, …), the record is
   read straight from arXiv. The arXiv DOI is added only when the entry cites the preprint,
   and a known published version is reported as a warning.
3. **Otherwise it searches Crossref twice**: a free-text search (title, first author and
   year), and a search that looks for the title words and the author names separately. The
   second one finds the paper even when the title is garbled, for example
   "Deep Learning *Methods*" for "Deep learning". Crossref's subtitles are joined to the title.
4. **If Crossref has nothing usable, OpenAlex is searched by title.** That covers ICML/PMLR,
   NeurIPS, JMLR and arXiv papers. When OpenAlex only knows the preprint of a conference paper,
   the entry is `verified` and no preprint DOI is put on it.
5. **Each candidate gets a score from 0 to 100.** The title similarity counts most. Matching
   authors add up to +5 and no shared author costs −3. The same year adds +2 and a year off
   by two or more costs −5. One title only counts as "containing" the other when it is most of
   it, so a record titled "Learning" can't match a nine-word title.
6. **A good score is not enough.** A candidate is rejected when it:
   - shares **no author** with your entry (then the entry is `not_found`, with the closest record named);
   - is a **review, erratum or comment** about the work, or an article for a `@book` entry;
   - has a **different title and other authors** (a related but different work);
   - is **2+ years** off (a reprint or another version), or a later record with no venue (junk);
   - is in a **clearly different venue** (abbreviations like *Nat. Med.* or *TPAMI* are fine;
     preprint servers and repositories don't count as venues).
7. **Among the candidates that pass**, the tool prefers the exact title, the same year, the
   published version over a preprint, and the same first page and volume. Only if two are still
   equal is the entry `ambiguous`.
8. **For an accepted match**, the official BibTeX is downloaded from doi.org, the content errors
   above are fixed, and OpenAlex is asked whether the paper is retracted. A DOI is only added
   when doi.org returns its BibTeX, which proves it resolves.

It also checks, without any lookup, for:
- unfilled placeholders (`YYYY-MM-DD`, `TODO`);
- leftover citation-manager text in titles (`: D. Li et al.`, `[PDF]`);
- **citation keys that don't fit their entry**, for example `wang2023self` holding a paper by
  Chen from 2022. That usually means the wrong paper was pasted under a key.

Entries are checked two at a time, below Crossref's limit for concurrent requests. A
104-entry file takes about a minute the first time and seconds after that (cached).

### `scholar find`: find papers for a topic or an abstract

```bash
uv run scholar find "Weakly supervised prediction of TP53 mutation from H&E whole-slide images"
uv run scholar find "$(cat abstract.txt)" --n 30 --from-year 2019 --out related.bib
uv run scholar find "tile selection multiple instance learning" --no-expand   # no LLM
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--n` | `20` | Maximum number of papers to keep. |
| `--from-year` | none | Only keep papers published in or after this year. |
| `--out` | `new_references.bib` | Where to write the BibTeX. **This file is overwritten.** |
| `--expand / --no-expand` | `--expand` | Use the local LLM to turn your text into 4–8 search queries. `--no-expand` searches your text as written and needs no Ollama. |

What it does:

1. **Writes search queries.** With `--expand`, the LLM turns your text into key concepts and
   short search queries. This is the only thing the LLM does.
2. **Searches.** Each query runs on OpenAlex and Semantic Scholar. The result lists are
   combined with Reciprocal Rank Fusion, so papers found by several queries rise to the top.
   Duplicates are merged by DOI. Retracted papers are dropped.
3. **Follows citations.** From the top 3 papers it collects the papers they cite and the
   papers that cite them.
4. **Filters for relevance.** A paper is kept only if its title and abstract share at least
   3 content words with your queries. This drops generic background papers such as ImageNet
   or VGG. The word list is in [search.py](../src/scholar_agent/discovery/search.py); edit
   `STOPWORDS` for your own field.
5. **Gets BibTeX.** Official BibTeX is downloaded from doi.org for each paper that has a DOI.
   Each entry gets a readable key such as `qu2021genetic` (first author, year, first long
   title word), with `b`, `c`, … added if two papers would get the same key. If doi.org
   returns BibTeX for a different DOI, that paper is skipped.

Papers without a DOI are listed in the table but get no BibTeX entry.

### `scholar ask`: see [section 3](#3-local-agent-scholar-ask)

---

## 2. MCP server (for Claude Code, Codex and others)

The MCP server gives your own coding assistant the same search and checking engine. The
assistant's model does the reasoning; the server only supplies real data. No Ollama is needed.

### Register the server

For Claude Code and Codex, see the [quick start](#quick-start-use-it-from-claude-code-or-codex).

**Codex, by editing the file instead** (`~/.codex/config.toml`):

```toml
[mcp_servers.scholar-agent]
command = "uvx"
args = ["--python", "3.12", "--from", "git+https://github.com/EbrahimiAmirHosein/Scholar-Agent", "scholar-mcp"]
```

**Any other MCP client** (JSON configuration, as used by Claude Desktop, Cursor and others):

```json
{
  "mcpServers": {
    "scholar-agent": {
      "command": "uvx",
      "args": ["--python", "3.12", "--from", "git+https://github.com/EbrahimiAmirHosein/Scholar-Agent", "scholar-mcp"]
    }
  }
}
```

**From a local clone** (if you are changing the code): replace the `uvx ...` part with
`uv --directory /absolute/path/to/scholar-agent run scholar-mcp`.

The server uses stdio: your client starts it when needed, and you don't run it yourself.
Optional settings such as `SCHOLAR_CONTACT_EMAIL` can be passed with your client's `env`
option, for example `claude mcp add -e SCHOLAR_CONTACT_EMAIL=you@uni.edu ...`.

### Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `search_papers` | `queries` (list of keyword queries), `per_query=10`, `from_year` | Up to 30 papers: title, authors, year, venue, DOI, OpenAlex ID, citation count, first 400 characters of the abstract |
| `expand_citation_graph` | `openalex_ids` (up to 5, such as `W2919115771`), `topic` (short keywords), `per_seed=10`, `from_year` | Papers the given ones cite and papers that cite them, filtered to `topic` |
| `get_bibtex` | `doi` | Official BibTeX from doi.org, with a readable citation key |
| `verify_reference` | `title`, plus optional `authors`, `year`, `doi` | Status, retraction flag, matched record and suggested corrections for one reference. The assistant uses this for plain-text citations (APA, IEEE, a numbered list). |
| `verify_bibtex` | `bibtex`: pasted text with one or many entries | Status of each entry, candidate papers for unclear ones, and the corrected BibTeX with your keys kept. Writes no files. |
| `verify_bib_file` | `path` to a `.bib` file, optional `out_dir`, optional `tex` (file or folder) | A compact summary (a few KB): counts, corrections as old → new, entries that need a decision with candidates, warnings, and the `\cite` cross-check. Writes `.corrected.bib`, `.report.md` and `.report.json` into `out_dir` (default: next to the `.bib`). |
| `check_citations` | `bib_path`, `tex` (file or folder) | Offline and instant: cited keys missing from the `.bib`, and entries never cited. |

The server tells the assistant which tool fits which kind of input, so you don't need to set
anything up.

### Optional: a stricter reference policy

To make the assistant follow stricter rules in a writing project, add a policy to it. Use
`CLAUDE.md` for Claude Code and `AGENTS.md` for Codex. A ready-made policy is in
[src/scholar_agent/AGENTS.md](../src/scholar_agent/AGENTS.md):

```markdown
# References policy
- Only cite papers returned by the scholar-agent MCP tools.
- Get BibTeX with scholar-agent get_bibtex. Never type BibTeX by hand.
- To check the bibliography, run verify_bib_file on references.bib and show me the report.
- Never overwrite references.bib; propose changes from references.corrected.bib.
- Keep all existing citation keys.
```

Example requests:

- *"Find 10 papers since 2020 on stain normalisation for computational pathology and add their BibTeX to references.bib."*
- *"Check references.bib and tell me which entries are wrong."*
- *"Is 'Attention is all you need' by Vaswani et al., 2017, a real paper? What is its DOI?"*

Unlike `scholar ask`, the MCP `get_bibtex` **returns** the BibTeX text and does not save it.
Your assistant writes it into your file. It doesn't know which keys your file already uses,
so check for duplicate keys when you add many entries at once.

---

## 3. Local agent (`scholar ask`)

A LangChain/LangGraph agent that runs on your local Ollama model and uses the same tools.
Nothing goes to a cloud LLM; only the scholarly APIs are queried.

```bash
ollama serve   # if Ollama isn't already running
uv run scholar ask "Find 8 papers on tile selection for weakly supervised mutation prediction from whole-slide images, with BibTeX."
uv run scholar ask "Check the file refs/thesis.bib"
uv run scholar ask "Does the paper 'Deep learning' by LeCun, Bengio and Hinton (2015) exist?"
```

How the agent works (the rules are in [graph.py](../src/scholar_agent/agent/graph.py)):

- It searches with 3–6 different queries, then follows the citations of the 2–4 best papers.
- It judges relevance from titles and abstracts and recommends only papers that fit your
  whole request.
- For each recommended paper it calls `get_bibtex`, which **saves the official entry to
  `agent_references.bib`** (or `SCHOLAR_AGENT_BIB_PATH`) and returns only the citation key.
  The model never sees or retypes the BibTeX text, so it can't corrupt it. A paper that is
  already in the file (same DOI) is not added again. A key that is already taken gets `b`,
  `c`, … added.
- Its answer lists each paper as citation key, title, year and one line on why it's
  relevant, and names the `.bib` file.
- If a tool fails (an API is down, a record is broken), the agent gets the error as a message
  and can retry or move on. The run doesn't crash.

Tips:

- Small models (around 4B parameters) work, but larger ones choose papers better. Set
  `SCHOLAR_OLLAMA_MODEL`, for example to `qwen3.5:14b`.
- Tool results are kept short (12 papers, 200-character abstracts) so they fit a small
  context window.
- `scholar ask` handles one question at a time; there is no memory between runs. For
  multi-turn use from Python, see `scratch_agent.py`:

```python
from scholar_agent.agent.graph import build_agent

agent = build_agent()
cfg = {"configurable": {"thread_id": "my-session"}, "recursion_limit": 40}
for q in ["Find papers on MIL for whole-slide images since 2019.", "Now only those that predict mutations."]:
    out = agent.invoke({"messages": [{"role": "user", "content": q}]}, config=cfg)
    print(out["messages"][-1].content)
```

---

## Using it as a Python library

```python
from scholar_agent.discovery.search import multi_search, filter_relevant
from scholar_agent.bibtex_out import paper_to_bibtex
from scholar_agent.verification.verifier import verify_bib_file

papers = multi_search(["tp53 mutation whole slide image", "weakly supervised mil histology"], from_year=2019)
papers = filter_relevant(papers, ["tp53 mutation prediction whole slide images"])
for p in papers[:5]:
    print(p.short())
    print(paper_to_bibtex(p))          # None if the paper has no DOI

for r in verify_bib_file("references.bib"):
    print(r.key, r.status.value, r.note)
```

---

## Project layout

```
src/scholar_agent/
  cli.py                 scholar command (verify, find, ask)
  mcp_server.py          scholar-mcp command (MCP tools)
  config.py              settings (SCHOLAR_* environment variables)
  http.py                shared HTTP client: retries, backoff, SQLite cache
  models.py              Paper, VerificationResult, Status
  bibtex_out.py          official BibTeX from doi.org, citation keys
  providers/             openalex.py, crossref.py, semantic_scholar.py
  discovery/             search.py (multi-source search, fusion, relevance filter),
                         citation_graph.py (references and citing papers)
  verification/          matching.py (title and author scoring), verifier.py (.bib checking)
  agent/                 graph.py (LangChain agent), tools.py, llm.py (Ollama),
                         query_expansion.py
tests/                   offline tests; every HTTP call is mocked
```

## Running the tests

```bash
uv run pytest -q
```

The tests never touch the network: API calls are mocked with `respx`.

## Limitations

- **`not_found` is not proof that a reference is fake.** Coverage of books, theses, preprints,
  non-English venues and very new papers varies.
- The relevance filter matches words, not meaning. It can drop a relevant paper that uses
  different terms. Lower `min_terms` in `filter_relevant` or edit `STOPWORDS` if it is too strict.
- Papers without a DOI can be found but get no BibTeX.
- Corrections use the publisher's metadata from doi.org, which is occasionally wrong too
  (for example, author order). The rules above keep changes to clear content errors, but
  review the report before you accept them.
- `scholar find --out` overwrites its output file. `scholar ask` only appends to its file.
