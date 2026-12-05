# ADR 0003: Microsoft Graph only (no EWS, no PowerShell)

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Veeam and older tools used Exchange Web Services (EWS) and PowerShell.
Microsoft is retiring EWS for Exchange Online, and PowerShell remoting does not
fit a Linux container well.

## Decision

All modules use Microsoft Graph (v1.0 where possible; beta only behind a
module setting, clearly marked).

## Consequences

- One auth model, one throttling model, one client to maintain.
- Some data is harder to reach through Graph (e.g. archive mailboxes,
  Recoverable Items, some Teams data). These are listed as known gaps per
  module and researched in spikes, not worked around with EWS.
