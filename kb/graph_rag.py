"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""
from __future__ import annotations

import argparse
import re
from collections import deque
from functools import lru_cache

from . import llm
from .chunking import build_chunks
from .flat_rag import generate
from .graph_build import canon, load
from .retriever import Retriever, get_retriever, tokenize

SKIP_RELATIONS = {"IN_SECTION", "NEXT", "MEMBER_OF"}   # structural: they connect everything to everything
HUB_DEGREE = 40                                        # do not expand *through* nodes busier than this
MAX_FACTS = 40
MAX_PAGES = 6


@lru_cache(maxsize=1)
def graph():
    return load()


@lru_cache(maxsize=1)
def _bm25_retriever() -> Retriever:
    return Retriever(build_chunks("heading"), use_embeddings=False)


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


# --------------------------------------------------------------------------- seeds
def seeds(question: str, g=None, k_pages: int = 3) -> list[str]:
    """Return seed node ids for the question, most specific first, no duplicates:
      1. every Symbol / Entity node whose canonical label occurs in the question
         (match whole words; for single-word labels require length >= 4 to avoid noise),
      2. the pages of the top-`k_pages` BM25 chunks for the question ("page:<slug>").
    """
    g = g or graph()
    normalized_question = canon(question)
    matches = []
    for node, data in g.nodes(data=True):
        if data.get("type") in {"Page", "Section", "Object"}:
            continue
        label = canon(data.get("label", ""))
        if not label or (" " not in label and len(label) < 4):
            continue
        pattern = rf"(?<![a-z0-9_]){re.escape(label)}(?![a-z0-9_])"
        if re.search(pattern, normalized_question):
            matches.append(node)
    matches.sort(key=lambda node: (-len(canon(_label(g, node))), node))

    result = list(dict.fromkeys(matches))
    for hit in _bm25_retriever().search(question, max(0, k_pages)):
        page_node = f"page:{hit['slug']}"
        if page_node in g and page_node not in result:
            result.append(page_node)
    return result


# --------------------------------------------------------------------------- expand
def expand(g, start: list[str], hops: int = 2) -> tuple[set[str], list[tuple]]:
    """Breadth-first walk from the seeds over edges in BOTH directions (g.out_edges and
    g.in_edges), up to `hops` steps. Ignore edges whose relation is in SKIP_RELATIONS.
    A node with total degree > HUB_DEGREE may be reached but is not expanded further
    (seeds are always expanded). Returns (visited nodes, list of traversed edges as
    (u, v, data) tuples, each edge once)."""
    seeds = [node for node in dict.fromkeys(start) if node in g]
    seed_set = set(seeds)
    visited = set(seeds)
    queue = deque((node, 0) for node in seeds)
    expanded = set()
    found_edges: dict[tuple, tuple] = {}

    while queue:
        node, depth = queue.popleft()
        if node in expanded or depth >= max(0, hops):
            continue
        if node not in seed_set and g.degree(node) > HUB_DEGREE:
            continue
        expanded.add(node)
        adjacent = list(g.out_edges(node, keys=True, data=True)) + list(g.in_edges(node, keys=True, data=True))
        for source, target, key, data in adjacent:
            if data.get("relation") in SKIP_RELATIONS:
                continue
            found_edges.setdefault((source, target, key), (source, target, data))
            neighbor = target if source == node else source
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, depth + 1))

    return visited, list(found_edges.values())


# --------------------------------------------------------------------------- textualize
def _edge_score(d: dict, question_tokens: set[str], g, u, v) -> float:
    """Prefer semantic (llm) edges and edges whose endpoints share words with the question."""
    words = set(tokenize(_label(g, u) + " " + _label(g, v)))
    return {"llm": 3.0, "derived": 1.0}.get(d.get("layer"), 0.5) + len(words & question_tokens)


def textualize(g, question: str, nodes: set[str], edges: list[tuple]) -> tuple[str, list[str]]:
    """Turn the subgraph into LLM context. Returns (context text, page slugs used).

    * Facts: keep llm-layer and RELATED/LINKS_TO/MENTIONS edges, rank them with _edge_score,
      keep the top MAX_FACTS, one line each:
          Chart.layout -[REQUIRES]-> chart.load   [graph-nexus-api-chart-layout] "evidence..."
      (llm edges carry an evidence quote; other edges just the source slug).
    * Passages: for the reached pages (page:<slug> nodes), rank them by how many kept facts
      cite them, keep MAX_PAGES, and add the best BM25 chunk *from that page* for the question.
      Format passages as "[slug] text" so generate() can cite them.
    """
    question_tokens = set(tokenize(question))
    relevant = [
        (u, v, data) for u, v, data in edges
        if u in nodes and v in nodes
        and (data.get("layer") == "llm" or data.get("relation") in {"RELATED", "LINKS_TO", "MENTIONS"})
    ]
    relevant.sort(key=lambda edge: (-_edge_score(edge[2], question_tokens, g, edge[0], edge[1]),
                                    edge[2].get("source", ""), edge[2].get("relation", ""),
                                    edge[0], edge[1]))
    kept_facts = relevant[:MAX_FACTS]
    lines = ["## Graph facts"]
    page_counts: dict[str, int] = {}
    candidate_pages = {node for node in nodes if node.startswith("page:") and node in g}

    for u, v, data in kept_facts:
        source = data.get("source", "")
        fact = f"{_label(g, u)} -[{data.get('relation', '')}]-> {_label(g, v)} [{source}]"
        evidence = data.get("evidence", "")
        if evidence:
            evidence_text = re.sub(r"\s+", " ", evidence).strip()
            fact += f' "{evidence_text}"'
        lines.append(fact)

        cited_pages = set()
        if source and f"page:{source}" in candidate_pages:
            cited_pages.add(f"page:{source}")
        for node in (u, v):
            if node.startswith("page:") and node in candidate_pages:
                cited_pages.add(node)
        for page_node in cited_pages:
            page_counts[page_node] = page_counts.get(page_node, 0) + 1

    retriever = _bm25_retriever()
    scores = retriever.bm25.scores(tokenize(question))
    best_chunk: dict[str, tuple[float, dict]] = {}
    for chunk, score in zip(retriever.chunks, scores):
        page_node = f"page:{chunk['slug']}"
        if page_node not in candidate_pages:
            continue
        if page_node not in best_chunk or score > best_chunk[page_node][0]:
            best_chunk[page_node] = (score, chunk)

    ranked_pages = sorted(
        candidate_pages,
        key=lambda page_node: (-page_counts.get(page_node, 0),
                               -best_chunk.get(page_node, (0.0, {}))[0], page_node),
    )[:MAX_PAGES]
    used_pages = []
    if ranked_pages:
        lines.append("\n## Source passages")
    for page_node in ranked_pages:
        item = best_chunk.get(page_node)
        if item is None:
            continue
        chunk = item[1]
        slug = chunk["slug"]
        lines.append(f"[{slug}] {chunk['text']}")
        used_pages.append(slug)
    return "\n".join(lines), used_pages


# --------------------------------------------------------------------------- answer
def answer(question: str, hops: int = 2, hybrid: bool = False) -> dict:
    """GraphRAG answer. hybrid=True also appends the flat-RAG top-4 chunks (graph + text)."""
    g = graph()
    start = seeds(question, g)
    nodes, edges = expand(g, start, hops)
    context, pages = textualize(g, question, nodes, edges)
    if hybrid:
        extra = [c for c in get_retriever().search(question, 4) if c["slug"] not in pages]
        context += "\n\n" + "\n\n".join(f"[{c['slug']}] {c['text']}" for c in extra)
        pages += list(dict.fromkeys(c["slug"] for c in extra))
    return {"answer": generate(question, context), "pages": pages, "seeds": start[:10],
            "subgraph": {"nodes": len(nodes), "edges": len(edges)},
            "context_tokens": llm.approx_tokens(context)}


def related(entity: str, g=None) -> list[str]:
    """Every semantic (llm-layer) edge touching an entity, for exploration in class."""
    g = g or graph()
    key = canon(entity)
    nodes = [n for n, d in g.nodes(data=True) if canon(d.get("label", "")) == key]
    out = []
    for n in nodes:
        for u, v, d in list(g.out_edges(n, data=True)) + list(g.in_edges(n, data=True)):
            if d.get("layer") == "llm":
                out.append(f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}  [{d['source']}]")
    return sorted(set(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--related")
    ap.add_argument("--hybrid", action="store_true")
    args = ap.parse_args()
    if args.related:
        print("\n".join(related(args.related)) or "(no semantic edges: did you build with the LLM layer?)")
    else:
        q = " ".join(args.question) or "Can I use the 3D view together with map mode?"
        out = answer(q, hybrid=args.hybrid)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]))
        print("seeds:", out["seeds"], "| subgraph:", out["subgraph"])
