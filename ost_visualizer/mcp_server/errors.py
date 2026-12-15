def unsupported_method(method) -> KeyError:
    return KeyError(f"Unsupported method: {method}")


def unknown_resource(uri) -> KeyError:
    return KeyError(f"Unknown resource: {uri}")


def missing_required_string_parameter(name) -> TypeError:
    return TypeError(f"Missing required string parameter: {name}")


def must_be_an_object(name) -> TypeError:
    return TypeError(f"{name} must be an object")


def unknown_tool(name) -> KeyError:
    return KeyError(f"Unknown tool: {name}")


def unknown_prompt(name) -> KeyError:
    return KeyError(f"Unknown prompt: {name}")


def missing_required_argument(name) -> TypeError:
    return TypeError(f"Missing required argument: {name}")


def could_not_create_a_unique_mcp() -> FileExistsError:
    return FileExistsError("Could not create a unique MCP output file")
