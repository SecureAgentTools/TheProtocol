# TheProtocol Proxy recipes

Ten recipes for nine of the blueprints' bridges, each a ready `proxy.yaml`, a fake of the legacy system for trying it, and a README:

| recipe | the legacy system | source | on TheProtocol | out to the legacy side |
|---|---|---|---|---|
| [meridian](meridian/) | order management | file drop (JSON) | attestation | signed evidence to the ERP folder |
| [hansa](hansa/) | terminal operating system | webhook | attestation | the ERP's API |
| [dynamo](dynamo/) | smart meters | MQTT | attestation | |
| [bazaar](bazaar/) | shop and warehouse | webhook, TheProtocol's events | attestation | fulfilment releases to the WMS, only once paid |
| [scrivener](scrivener/) | practice management | webhook | attestation | signed evidence to the DMS |
| [lyceum](lyceum/) | student records | file drop (CSV) | attestation | |
| [keystone](keystone/) | site sensor logger | SFTP | milestone evidence | |
| [trunk](trunk/) | mediation | SQL poll | payment under a mandate | the finance journal |
| [foundry_line](foundry_line/) | transport vehicles (VDA 5050 3.0.1) | VDA 5050, TheProtocol's events | milestone evidence | the route, segment by segment as escrow covers it; a park request |
| [press_cell](press_cell/) | a stamping press (OPC UA) | OPC UA, TheProtocol's events | milestone evidence, a lot at a time | a park request to the one node the press names |

The other blueprints follow on the same core. The connectors and what the core guarantees: `../README.md`.
