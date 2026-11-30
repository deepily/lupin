> Part 6 of 6 of the [Decision Proxy — Admin Guide](../proxy-admin-guide.md): known limitations, related docs.

## 9. Known Limitations

The `/api/proxy` routes were retired in v0.2.5, together with the trust dashboard and ratification pages.
The open limitation recorded here, a proxy notification batch shared by every user, went with them.

---

## Related Documentation

- **Notification API Reference**: `src/docs/notification-api.md` — comprehensive notification system docs
- **WebSocket Events**: `src/docs/websocket-events.md` — event catalog including `proxy_decision_new`
- **Decision Proxy Architecture**: `src/rnd/2026.02.14-swe-team-phase-4-decision-proxy-architecture/`. Design context and 4-layer architecture
- **Automated Interactive Testing**: `src/docs/automated-interactive-testing.md` — proxy auto-answer testing guide
