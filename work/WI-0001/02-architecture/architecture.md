# Architecture

## Context and components

(to be filled) A Mermaid diagram of the components, where each runs (container, host) and the trust boundaries.

```mermaid
flowchart LR
  user[User] --> app[App container]
  app --> db[(MariaDB container)]
```

| Component | Runs on | Responsibility | Talks to |
| --- | --- | --- | --- |
| (to be filled) | | | |

## Key interactions

(to be filled) A Mermaid sequence diagram for each interaction that crosses a trust boundary or changes data.

## Decisions

List the decision records in `decisions/` (copy `adr-template.md`).
