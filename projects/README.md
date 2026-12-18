# Independently deployed projects

[Portal](portal/) is the optional server for distributing signed policy and
list updates. Run it locally with `just portal-run` and test it with
`python3 -m pytest projects/portal/tests`. Its [Containerfile](portal/Containerfile)
builds separately from the operating system.

The computer's end of the connection lives in
[the sync client](../services/kosherd/src/kosherd/sync.py).
