# ADR-004: Authorisation model, status machine, rank and edit conflicts

- Status: accepted
- Date: 2026-11-22

## Context

SEC-023 to SEC-031, SEC-068, SEC-074, REQ-014 to REQ-029, REQ-052, REQ-062. Roles Reporter, Triager, Admin plus the per-item role "assignee"; rights depend on item status.

## Decision

- One policy module holds every rule as a pure function `can(user, action, item=None) -> bool` (actions: capture, edit_fields, set_priority, set_rank, set_assignee, move_status(to), upload, remove_attachment, manage_users, read_audit and so on). Views never test roles themselves.
- Deny by default (SEC-023): a global middleware refuses any URL whose view lacks a `@policy(action)` declaration, except login, logout-for-pending-states, static files and the internal health route (see Requirement issues in `architecture.md`). A test enumerates `urlpatterns` and fails for a view without a declaration.
- Status machine: a table `{(from, to): roles}` copied from `requirements.md`, consulted by one function; any pair not in the table is refused with no change (SEC-029, SEC-030, REQ-025). The assignee rule is an extra condition on (In progress, Ready for testing) only.
- Field allowlists (SEC-074): one Django `Form` per action and role, with explicit `fields`; request keys not in the form are never read. Reporter, created date, version, updated date, rank and status are never form fields on capture (REQ-006, REQ-005). Role is a field only on the Admin user form.
- Attachment rights follow the item edit rights (UD-10) through the same `can()`.
- Item reads need only authentication (UD-01); existence and item-to-attachment link are checked in the query (`Attachment.objects.get(id=a, item_id=i)`, 404 otherwise, SEC-028).
- Rank (REQ-052, REQ-062): integer column, unique `(priority, rank)`; every change (capture, move, priority change, reopen keeps values) runs in one transaction that first locks the affected level with `SELECT ... FOR UPDATE` on its rows, then renumbers 1..n. To avoid transient duplicate-key errors on the unique index (MariaDB checks row by row), renumbering is two steps inside the transaction: first every affected row's rank is moved by +100,000 with one `F()` update (no collision, because a level never holds that many items), then each row gets its final rank (PF-013c). The updated date of items that only shifted is not changed (REQ-010).
- Edit conflicts (REQ-029): integer `version` column, compare-and-increment in the UPDATE (`WHERE id=? AND version=?`); zero rows updated means refuse with a reload message.
- Every state-changing handler runs in one DB transaction (`ATOMIC_REQUESTS`) that includes its audit insert (ADR-010), so an action without its audit entry is rolled back.

## Options rejected

- django-guardian or object-permission packages: the rules are few and role plus status driven; a small pure function is easier to test exhaustively.
- Decorator-per-role scattered in views: invites missed checks.
- Database triggers for transitions: hides logic from tests; not needed.
- Gap-numbered ranks (10, 20, 30): REQ-062 requires 1..n without gaps.

## Consequences

- Phase 3 needs a full matrix test (role x status x action) generated from the policy table.
- Row locks on a level serialise rank changes in that level; acceptable at this scale.
