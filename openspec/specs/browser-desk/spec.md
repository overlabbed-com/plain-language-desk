# browser-desk Specification

## Purpose

Define the optional browser review surface: when it exists, the human confirmation it requires, and the accessibility and safety properties that keep it a review tool rather than a publisher.

## Requirements

### Requirement: The browser desk is opt-in and same-origin

The browser desk SHALL be off by default and served at `/` and `/desk` only when `ENABLE_UI` is truthy (`1`, `true`, `yes`, or `on`, case-insensitive); otherwise both routes MUST return 404 without affecting API or MCP. When served it SHALL send a same-origin Content-Security-Policy, `Cache-Control: no-store`, and keep its access token in session storage only.

#### Scenario: Disabled desk returns 404
- **WHEN** `ENABLE_UI` is not enabled
- **THEN** `/` and `/desk` return HTTP 404 and the API routes remain available

#### Scenario: The page loads without a token
- **WHEN** `ENABLE_UI` is on, a token is configured, anonymous access is not allowed, and the caller has no token
- **THEN** `/` returns the page HTML while `/v1/score` still returns 401

#### Scenario: Enabled desk is served with a CSP
- **WHEN** `ENABLE_UI=1`
- **THEN** the response contains the page and a same-origin Content-Security-Policy with `no-store`

#### Scenario: The token is not put in local storage
- **WHEN** a user enters the access token in the desk
- **THEN** it is held in session storage, not local storage

### Requirement: The desk is review-only and requires confirmation

The desk SHALL be review-only: Accept, Copy, and Download MUST stay disabled until the reviewer confirms they compared the original and draft, and MUST remain blocked for rejected, unverified, or not-applicable form checks. Accept SHALL only replace the editor text; no publish or send path exists, and the interface MUST state that form checks passed while meaning is not checked.

#### Scenario: Confirmation unlocks the actions
- **WHEN** a form-verified draft is shown and the review confirmation box is not checked
- **THEN** Accept, Copy, and Download are disabled

#### Scenario: A rejected draft cannot be accepted
- **WHEN** the draft's form checks are rejected or unverified
- **THEN** Accept, Copy, and Download stay disabled even after the box is checked

#### Scenario: Accept is not publication
- **WHEN** the reviewer accepts a draft
- **THEN** only the editor text changes and no publish request is made

### Requirement: The desk shows an accessible true diff and finding navigation

The desk SHALL show findings with source highlights and a true diff whose removed and added spans use `<del>` and `<ins>` plus text labels, never color alone. Activating a finding SHALL move focus to its source span and say whether it appears in the draft. All user text and imported packs MUST be rendered with text nodes, not `innerHTML`, and every control MUST have an accessible name and visible keyboard focus.

#### Scenario: A diff has text markers
- **WHEN** a draft changes a span of text
- **THEN** the removed span is marked `<del>` with "Removed:" and the added span is `<ins>` with "Added:"

#### Scenario: Finding activation moves focus
- **WHEN** a user activates a finding link
- **THEN** focus moves to the matching source span and a status message says whether it is in the draft

#### Scenario: Malicious document text is inert
- **WHEN** document text or an imported pack contains HTML or script syntax
- **THEN** it renders as text and is not inserted as HTML

### Requirement: The desk announces status and operates by keyboard

The desk SHALL expose score and review status regions with `role="status"` and `aria-live="polite"`, give every control an accessible name, and use native keyboard-operable controls without trapping focus. A reduced-motion preference MUST disable animation.

#### Scenario: Status changes are announced
- **WHEN** a score or review result becomes available
- **THEN** it appears in a polite live region

#### Scenario: The user can reach every control by keyboard
- **WHEN** the user tabs through the page
- **THEN** every button, select, checkbox, and file input is reachable and shows focus

### Requirement: Reusable packs stay in browser storage

The desk SHALL store reusable glossary, protected-term, and audience-preset packs in browser local storage by default and allow the user to clear them. Imported packs MUST be schema-validated and size-bounded before storage and rendered as untrusted text. Server persistence MUST NOT be added.

#### Scenario: A saved pack can be cleared
- **WHEN** the user chooses to clear saved packs
- **THEN** the browser storage entries are removed

#### Scenario: An oversized pack is rejected
- **WHEN** an imported pack exceeds its size or schema bound
- **THEN** it is rejected before storage

#### Scenario: Pack content is not code
- **WHEN** a saved pack contains HTML-like text
- **THEN** it renders as plain text and is never treated as code or a URL target
