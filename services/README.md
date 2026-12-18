# On-device services

These components run on the family computer. The independently hosted
[portal](../projects/portal/) has its own deployment.

| Task | Starting points |
|---|---|
| Follow an Admin change | [Client](kosherd/src/kosherd/client.py) → [D-Bus contract](kosherd/src/kosherd/data/org.kosherlinux.Daemon1.xml) → [authorization](kosherd/src/kosherd/access.py) → [daemon](kosherd/src/kosherd/daemon.py) |
| Change a stored setting | [Policy model](kosherd/src/kosherd/policy.py), [schema](../policy/schema/policy.schema.json), [apply the policy](kosherd/src/kosherd/apply.py) |
| Trace a browser request | [Proxy addon](mitm/kosher_filter.py), [page rules](kosherd/src/kosherd/pagescan.py), [image checks](kosherd/src/kosherd/vision.py) |
| Follow an AI reply | [AI proxy](kosherd/src/kosherd/ai_proxy.py), [stream handlers](kosherd/src/kosherd/ai_api.py), [structured data](kosherd/src/kosherd/ai_json.py) |
| Follow a search | [HTTP front end](search/src/kosher_search/server.py), [search backend](kosherd/src/kosherd/search.py) |
| Find what starts a service | [System units](../os-image/files/usr/lib/systemd/system/) |

From the repository root, run `python3 -m pytest services/search/tests`
or `python3 -m pytest services/kosherd/tests/test_mitm_addon.py`. The proxy
addon and its browser scripts install together. Their integration tests live
with the policy and enforcement tests in [kosherd/tests](kosherd/tests/).
