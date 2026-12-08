# FogFlow Release Notes

## Release quality status

This release preparation preserves Flask, React, SQLite, the Python scheduler,
the Virtual Fog Lab, iFogSim2 adapter, Demo Mode, and physical worker behavior.

## Phase 7 additions

- Configurable CORS origins with safe development defaults.
- Secret-free detailed component status at `/api/status`.
- Per-request IDs and structured backend request logs.
- Security response headers for browser clients and Nginx.
- Deployment-independent production configuration examples.
- Concise architecture, deployment, API, and demonstration documentation.

## Known limitations

- The dashboard API remains intentionally unauthenticated; deployment must
  restrict network and/or proxy access.
- Application-level distributed rate limiting is not established; enforce limits
  at the trusted reverse proxy or access gateway for production.
- iFogSim2 fault injection is unsupported.
- Resource forecasting remains unavailable without historical resource series.
- iFogSim2 execution cost and some energy intervals may remain incomplete.
- A real deployment and multi-machine worker certification must be performed
  separately; automated tests do not establish that deployment status.
