# 09 - Vector Data Model (LLM / RAG)

> **Phase 6 - Data Modeling** · Document 09 of 18

## Scope

Vector store (Qdrant-style) for curated EO and environmental event context.

## Embedding Types

| Type | Source | Use |
| --- | --- | --- |
| Document | EO data guides, ADRs, reports | knowledge RAG |
| Geo-event | fire/flood event cards | situational Q&A |

## Document Structure

| Field | Description |
| --- | --- |
| `chunk_id` | unique chunk |
| `embedding` | float vector |
| `source_ref` | source or AOI key |
| `text` | chunk content |
| `metadata` | date, domain, classification |

## RAG Indexing

```mermaid
flowchart LR
    Docs["Docs/Events"] --> Chunk["Chunk"] --> Emb["Embed"] --> VDB["Vector index"]
    Q["Query"] --> Emb2["Embed"] --> VDB --> LLM["LLM answer"]
```

Mission and telemetry semantics are outside this repository's scope. Metadata filters tie vectors back to source and AOI identifiers for grounded, traceable answers.

## Cross References

- [08-feature-store.md](08-feature-store.md) · [15-governance.md](15-governance.md)
