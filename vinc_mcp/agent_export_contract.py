AGENT_PACK_VERSION = 2
AGENT_PACK_KIND = "community-agent"
AGENT_IMPORT_CAPABILITY = "community-agent-safe-import"


def required_reader():
    return {"capability": AGENT_IMPORT_CAPABILITY, "version": AGENT_PACK_VERSION}
