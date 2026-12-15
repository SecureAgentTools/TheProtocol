/**
 * V0685 85-LC8: the software the stack runs on, in one list that the classic landing page's "The Stack" section and the
 * story page's footer both read, so the two never drift. Names only: no versions, no logos.
 *
 * Every name is in use, checked on 2026-12-14 against the code (the console's package.json, the registry's and the
 * operator tool's requirements, the SDK's extras, the composes and the frame kit); the check before it was 2026-09-21.
 * Since then MQTT (the SDK's machine lane, an extra over paho-mqtt) and axe-core (the console suite's accessibility
 * check) were added, and nothing was dropped. Fiat providers stay off the list while the fiat lane ships off.
 */
export const STACK_SOFTWARE: readonly string[] = Object.freeze([
  'Python', 'FastAPI', 'Gunicorn/Uvicorn', 'Pydantic', 'SQLAlchemy', 'Alembic', 'NumPy/SciPy', 'pytest',
  'PostgreSQL', 'PgBouncer', 'Redis', 'Redpanda/Kafka', 'Docker', 'nginx', 'Caddy', "Let's Encrypt", 'Forgejo Actions',
  'SPIFFE/SPIRE', 'OPA', 'mTLS', 'Ed25519', 'JWT', 'OAuth 2.0', 'DIDs', 'ANP/DIDWba',
  'CQRS', 'Event Sourcing', 'Saga/2PC', 'EigenTrust++', 'Noir ZKP', 'Barretenberg',
  'MCP', 'A2A Protocol', 'JSON-RPC 2.0', 'OpenAPI', 'WebSocket', 'SSE', 'MQTT', 'Web Push', 'ntfy', 'Claude API',
  'Vue 3', 'TypeScript', 'Vite', 'Pinia', 'Vue Router', 'vue-i18n', 'Tailwind CSS', 'PWA', 'Axios', 'DOMPurify', 'MiniSearch',
  'CesiumJS', 'Three.js', 'Chart.js', 'Mermaid', 'Markdown-It', 'Vitest', 'Playwright', 'axe-core',
  'Prometheus', 'VictoriaMetrics', 'Grafana', 'Alertmanager', 'cAdvisor',
])
