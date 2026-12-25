# The version that ran on AWS

Podium began as a multi-tenant assistant on AWS and ran there until August 2026. This page describes that version as it
was. Today's Podium replaced much of it: the interface, the model layer, the worker and the queue. What it looks like
now is in [ARCHITECTURE.md](ARCHITECTURE.md), and how to bring the hosted version back is in [PAUSED.md](PAUSED.md).
The last commit of the old version is [`81b8451`](https://github.com/RogerFlores3113/podium/tree/81b8451).

## Architecture

```
Browser
  │ HTTPS
  ▼
Cloudflare Tunnel ──► ECS Fargate: API (FastAPI + SSE streaming)
                          │              │
                          │         ECS Fargate: arq worker
                          │              │
                      RDS Postgres   Valkey (EC2 t4g.nano)
                   + pgvector HNSW
                          │
                      S3 (documents)   KMS (key encryption)
                          │
                 outbound only ──► OpenAI / Anthropic / Ollama / Tavily / E2B / Clerk
```

**Stack:** FastAPI · LiteLLM · pgvector · arq · Alembic · Clerk · Next.js 14 · Tailwind · Terraform · Cloudflare Tunnel · GitHub Actions

## Why this stack

**FastAPI + SSE streaming** — FastAPI's async-first design pairs naturally with server-sent events. When the agent chains multiple tool calls before responding, the user sees real-time progress rather than a blank wait. A synchronous framework would have required polling or WebSockets with more complexity.

**LiteLLM** — Single interface for OpenAI, Anthropic, and Ollama. Adding a new provider is one line of config, not a new integration. The alternative (direct SDK calls per provider) would have meant 3× the API-interaction code to maintain.

**pgvector with HNSW index** — Postgres already handles auth, conversations, and documents — adding pgvector avoids a separate vector database service, reducing infra cost and operational complexity. HNSW (hierarchical navigable small world) gives O(log n) approximate nearest-neighbor search without a full index scan.

**arq (async Redis queue) + Valkey** — Memory extraction runs in the background after each conversation without blocking the SSE stream. arq is a lightweight job queue that runs in the same Python process ecosystem; Valkey is a Redis-compatible open-source fork that replaced ElastiCache at roughly 10% of the cost on a t4g.nano.

**Clerk** — Auth is the highest-risk surface to hand-roll. Clerk provides JWKS-backed JWT verification, session management, and social login. The tradeoff is a vendor dependency; the mitigation is that the custom HS256 guest JWT path shows the underlying auth mechanics clearly.

**Next.js 14 App Router + Tailwind** — App Router supports React Server Components for static routes (landing, settings) while client components handle streaming chat. Tailwind's utility classes keep the component CSS co-located and avoid stylesheet sprawl.

**E2B sandboxed Python execution** — The alternative (subprocess on the API server) is a security hole. E2B runs user code in an isolated VM with a timeout; the only attack surface is what the agent constructs as a code string, which is already constrained by the system prompt.

**Cloudflare Tunnel instead of an ALB** — The ALB was the single most expensive line item ($16/mo for traffic this project doesn't have). Cloudflare Tunnel terminates TLS, provides DDoS protection, and routes directly to the ECS task at zero cost. The tradeoff is a Cloudflare dependency for ingress; the mitigation is that the tunnel config lives in Terraform and the cutover is reversible.

**AWS ECS Fargate on public subnets** — Avoids NAT Gateway charges ($32+/mo) by assigning a public IP to each task. Inbound is closed entirely (the tunnel makes outbound connections to Cloudflare); outbound is open for LLM and tool API calls.

## What I built and learned

- **Right-sized infra from "tutorial defaults" to actual demand** — started at ~$114/mo and cut to ~$57/mo (≈50%) by removing the ALB in favor of a Cloudflare Tunnel, replacing ElastiCache with self-hosted Valkey on a t4g.nano, halving the worker's Fargate memory after measuring actual usage, and keeping all tasks on public subnets to skip NAT Gateway charges. The architecture handled the cuts cleanly because the boundaries were correct — the lesson was that "production-grade" doesn't mean "expensive by default."
- **Dual-auth middleware** — tries Clerk RS256 first, falls back to HS256 guest JWTs; handles two completely different token shapes in one path without leaking either codepath into the routers.
- **SSE streaming separated from background persistence** — implemented streaming first, then realized arq's job model didn't compose with an open SSE response; split the agent loop from persistence so the stream stays hot while memory extraction queues up behind it.
- **pgvector HNSW for two read patterns from one index** — same cosine-similarity index serves both memory retrieval and document search; guest sessions transparently union their results against a shared seed corpus by changing the WHERE clause, not the index.
- **E2B sandboxed Python via the agent loop** — the agent can write code, run it in an isolated VM, and continue the conversation with the output. The hard part wasn't the sandbox — it was propagating intermediate tool events back through the SSE channel without breaking framing.
- **Working with AI-assisted code on a real codebase** — the codebase was built with heavy AI assistance, but I own every line: I can extend it, debug it, and defend any architectural decision in it. The cost-cutting milestone was the proof — ripping out ALB / ElastiCache / oversized workers required understanding the system end-to-end, not just nudging an agent.

## Stack

| Layer | Tech |
|---|---|
| API | FastAPI, SSE streaming, LiteLLM |
| Memory + search | pgvector HNSW, text-embedding-3-small |
| Background jobs | arq + Valkey |
| Auth | Clerk (JWKS RS256) + custom HS256 guest JWTs |
| Key encryption | AWS KMS |
| Storage | S3 (prod), local filesystem (dev) |
| Frontend | Next.js 14 App Router, Tailwind CSS |
| Ingress | Cloudflare Tunnel (TLS termination + DDoS) |
| Infra | AWS ECS Fargate, RDS Postgres 16, Terraform |
| CI/CD | GitHub Actions (test on PR, deploy on merge to main) |
