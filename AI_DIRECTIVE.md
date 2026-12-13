# Maintaining cli-core-yo 3

Use the [public contract](SPEC.md), [integration examples](docs/integration.md) and [migration guide](docs/migration-v3.md). The library embeds in a service’s Python entry point. It does not ship a service executable.

## Command design

- Construct `CliSpec` and call `run(spec, argv)`. Preserve the returned integer. Send result data through the output helpers.
- Register commands through `CommandRegistry` before it freezes. Use public grouping, ordering and replacement methods. Give every command an explicit `mutates_state` declaration.
- Keep registration and planning free of writes. A previewable operation returns `Plan(value, preview)` and supplies a separate apply handler. Expose only approved fields.
- Let Click parse the command. Declare forwarding on the relevant leaf. Keep authorization, server lifecycle and recovery in the service.
- Use `service_settings` for launchers and `get_context` inside the command. Never carry invocation state across calls. Use explicit configuration, backend and certificate sources.

## Output and diagnostics

Use `print_text` for literal paths and shell lines. Use `emit_json` for one result and `emit_jsonl` for events. Keep diagnostics on stderr. Preserve machine-readable field meanings in the service. A command’s runtime report must use its own registered prerequisite tags and guard mode.

## Documentation and maintenance

Keep the public specification and examples aligned with the implementation. Explain breaking changes in the migration guide. The optional validator describes registrations. It cannot establish callback behavior. Keep private consumer examples, credentials, planning notes and operational records out of public artifacts.
