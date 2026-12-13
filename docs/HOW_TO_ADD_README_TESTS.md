# Maintaining executable README examples

The existing README harness uses `mktestdocs` with shared Python state. Python fences execute in document order. Console and TOML blocks illustrate terminal output and packaging. A standalone script belongs in [examples](../examples/word_tool.py).

Keep README definitions importable without network access, service credentials or deployment state. Define the plugin and the entry function together. Place writes in apply handlers and avoid invoking them while defining an example.

The harness supplies temporary XDG locations and a script-like argument list. It does not install a sample console command or start a service. Use the [API reference](../SPEC.md) to describe what an installed command returns.
