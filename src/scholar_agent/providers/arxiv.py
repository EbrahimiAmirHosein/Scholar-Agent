"""arXiv: preprints, which Crossref barely covers. Free API that asks for at most 1 request per 3 s."""

import threading
import time
import xml.etree.ElementTree as ET

from scholar_agent.http import Cache, get_client
from scholar_agent.models import Paper

API = "http://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_lock = threading.Lock()
_last_call = [0.0]


def get_by_id(arxiv_id: str) -> tuple[Paper, str | None] | None:
    """(record, DOI of the published version if arXiv knows one), or None for an unknown ID."""
    client, params = get_client(), {"id_list": arxiv_id}
    with _lock:  # throttle only real requests, not cache hits
        if client.cache.get(Cache.key(API, params, "")) is None:
            time.sleep(max(0.0, 3.0 - (time.time() - _last_call[0])))
            _last_call[0] = time.time()
        text = client.get_text(API, params=params)
    entry = ET.fromstring(text).find("a:entry", NS) if text else None
    title = entry.findtext("a:title", "", NS) if entry is not None else ""
    if not title or "api/errors" in entry.findtext("a:id", "", NS):
        return None
    authors = []
    for name in (a.findtext("a:name", "", NS) for a in entry.findall("a:author", NS)):
        parts = name.rsplit(" ", 1)
        authors.append(f"{parts[-1]}, {parts[0]}" if len(parts) == 2 and "," not in name else name)
    published = entry.findtext("a:published", "", NS)
    rec = Paper(title=" ".join(title.split()), authors=authors, year=int(published[:4]) if published else None,
                venue="arXiv", doi=f"10.48550/arxiv.{arxiv_id}".lower(), kind="preprint", source="arxiv")
    return rec, (entry.findtext("arxiv:doi", "", NS) or None)
