# -*- coding: utf-8 -*-
from __future__ import annotations

import re

BUILD_GRAPH = "build-graph-from-documents"

_DESCRIPTION = ("Build the graph from stored documents in about three tool calls per document: "
                "read it once, write its concepts in one call, then its relations and records "
                "in one call.")

_ARGUMENTS = [{
    "name": "doc_ids",
    "description": "Optional doc ids to work on, separated by commas or spaces. Omit to list "
                   "the stored documents first.",
    "required": False,
}]

_DOC_ID = re.compile(r"[^\s,`]+")

_BUILD_GRAPH_TEXT = """\
Build this graph from documents already stored in it, in as few tool calls as you can.

The daily limit counts tool calls, not nodes, and the write tools take many items per call. \
So work in batches: about three calls per document, never one call per concept, record or edge.

{documents}

Once, before the first write: call vinc_conventions to learn the node kinds, relation names \
and existing domains to reuse.

For each document:
1. Read it once with vinc_doc_get(doc_id). Skip this when its full text is already in this \
conversation. If verified is false, say so and skip the document instead of building from \
partial text.
2. Write its concepts in one call: vinc_doc_extract_apply(doc_id, candidates: \
[{{title, one_liner}}, ...]) with your own list of the document's key concepts. Skip \
vinc_doc_extract_preview, since you chose the list. Write each title the way the document writes \
it, so the server links the concept to the passages that mention it. The server derives each \
id as concept:<slug>, with the slug returned on each candidate, and reuses an existing concept \
with the same slug instead of overwriting it. If apply is refused because the document has no \
topic, give it one with vinc_doc_put(doc_id, text, topic) and apply again.
3. Write everything else in one call: a single vinc_ingest whose nodes and edges carry the \
relations between the concepts (relates_to, prerequisite_of, derives_from, inherits_from), a \
record for each claim, figure or fact the document states, with a relates_to edge from the \
record to each concept it is about, and a decision with about edges if the document records \
one. Link each record to its source with derives_from to concept:doc.<doc_id>. Refer to the \
concepts from step 2 by id instead of sending them again. Read warnings in the reply: merged \
counts only what landed.

Do not search for each concept. When you need an id this session has not seen, one \
vinc_search for the document is enough. If the work belongs in a team space, pass the same \
space on every call.

At the end, report for each document the calls it took, the concepts created and matched, \
the records and edges merged, and any warnings."""


def is_builtin(name: str) -> bool:
    return str(name or "").strip() == BUILD_GRAPH


def listed() -> list[dict]:
    return [{"name": BUILD_GRAPH, "description": _DESCRIPTION, "arguments": _ARGUMENTS}]


def _documents_line(raw) -> str:
    ids = _DOC_ID.findall(str(raw or ""))
    if not ids:
        return ("Documents: list them with one vinc_doc_list call (limit up to 200), then work "
                "through them one at a time.")
    return "Documents: " + ", ".join(f"`{i}`" for i in ids) + "."


def get(name: str, arguments: dict | None) -> dict:
    if not is_builtin(name):
        raise ValueError(f"unknown prompt: {name}")
    text = _BUILD_GRAPH_TEXT.format(documents=_documents_line((arguments or {}).get("doc_ids")))
    return {"description": _DESCRIPTION,
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}
